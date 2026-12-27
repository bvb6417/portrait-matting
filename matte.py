"""Local portrait matting. RGB in, straight-alpha RGBA out."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import sys

import cv2
import numpy as np
from PIL import Image, ImageOps, ImageDraw

ROOT = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
ASSETS = Path(getattr(sys, "_MEIPASS", ROOT))
METHODS = {"auto": "智能精修", "modnet": "人像模型", "channel": "发丝通道",
           "color": "纯色背景", "alpha": "原蒙版修边"}
EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".jfif"}


@dataclass(frozen=True)
class Options:
    method: str = "auto"
    channel: str = "auto"
    strength: int = 80
    despill: int = 75
    shift: int = 0
    feather: float = 0
    tolerance: int = 28
    spill: str = "auto"


def read(path):
    with Image.open(path) as im:
        return ImageOps.exif_transpose(im).convert("RGBA")


def inputs(paths):
    seen = set()
    for raw in paths:
        p = Path(str(raw).strip().strip('"')).resolve()
        files = sorted(p.iterdir()) if p.is_dir() else [p]
        for f in files:
            if f.suffix.lower() in EXT and f.is_file() and f not in seen:
                seen.add(f)
                yield f


@lru_cache(maxsize=1)
def session():
    import onnxruntime as ort
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 4
    opts.inter_op_num_threads = 1
    model = ROOT / "modnet.onnx"
    if not model.exists():
        model = ASSETS / model.name
    if not model.exists():
        raise FileNotFoundError("缺少 modnet.onnx，可改用纯色背景或原蒙版修边")
    return ort.InferenceSession(str(model), opts, providers=["CPUExecutionProvider"])


def model_alpha(rgb):
    h, w = rgb.shape[:2]
    # A headshot pasted on white paper can end high above the page bottom.
    # Infer only over its occupied rectangle and extend the last clothing row.
    content = np.min(rgb, axis=2) < 240
    rows = np.where(content.mean(axis=1) > .02)[0]
    if len(rows) and rows[-1] < h*.96 and rows[-1] - rows[0] > h*.2:
        y1 = rows[-1]+1
        y0 = max(0, rows[0]-int((y1-rows[0])*.12))
        cols = np.where(content[y0:y1].mean(axis=0) > .025)[0]
        if len(cols) and cols[-1]-cols[0] > .15*w:
            x0, x1 = max(0,cols[0]-w//20), min(w,cols[-1]+w//20+1)
            a = np.zeros((h,w), np.float32)
            a[y0:y1,x0:x1] = infer(rgb[y0:y1,x0:x1])
            return a
    return infer(rgb)


def infer(rgb):
    height = rgb.shape[0]
    rgb = cv2.copyMakeBorder(rgb,0,height//9,0,0,cv2.BORDER_REPLICATE)
    h, w = rgb.shape[:2]
    scale = min(512 / min(w, h), 1024 / max(w, h))
    size = tuple(max(64, round(v * scale / 32) * 32) for v in (w, h))
    data = cv2.resize(rgb, size, interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
    data = np.ascontiguousarray(data.transpose(2, 0, 1)[None], np.float32)
    data = data / 127.5 - 1
    a = session().run(None, {"input": data})[0][0, 0]
    return cv2.resize(a, (w, h))[:height].clip(0, 1)


def portrait_edges(a):
    # Remove detached flecks. Preserve the lower corners of cropped jackets
    # only where the same columns have a continuous opaque band above them.
    h, w = a.shape
    _, labels, stats, _ = cv2.connectedComponentsWithStats((a > .18).astype(np.uint8))
    small = stats[:,cv2.CC_STAT_AREA] < .008*h*w
    small[0] = False
    a[small[labels]] = 0
    nearby = cv2.dilate((a >= .18).astype(np.uint8), np.ones((7,7),np.uint8))
    a[nearby == 0] = 0
    lower = a[int(.65*h):]
    if (lower[-1] > .9).mean() > .55:
        n = max(2,h//24)
        solid = cv2.erode(lower, np.ones((n,1),np.uint8)) > .97
        filled = np.maximum.accumulate(solid,axis=0)
        lower[filled] = 1
    return a


def key_alpha(rgb, tolerance):
    # Only remove background connected to the top / sides, protecting enclosed whites.
    h, w = rgb.shape[:2]
    n = max(1, round(min(h, w) * .03))
    corners = np.concatenate([rgb[:n, :n], rgb[:n, -n:]], 1)
    key = np.median(corners.reshape(-1, 3), 0).astype(np.float32)
    dist = np.max(np.abs(rgb.astype(np.float32) - key), axis=2)
    lo, hi = tolerance * .55, tolerance * 1.55
    _, labels = cv2.connectedComponents((dist < hi).astype(np.uint8))
    ids = np.unique(np.concatenate((labels[0], labels[:, 0], labels[:, -1])))
    connected = np.isin(labels, ids[ids != 0])
    return np.where(connected, ((dist - lo) / (hi - lo)).clip(0, 1), 1)


def local_matte(rgb, a, opt, radius, refine, transparent, white):
    """Use trusted pixels on both sides of each edge to set local channel levels."""
    r = radius
    def mean(x):
        return cv2.boxFilter(x, -1, (2*r+1, 2*r+1), normalize=True)

    fg = ((a - .86) / .13).clip(0, 1)
    rim = None
    if transparent:
        a = a.copy()
        core = cv2.erode(a, np.ones((5,5), np.uint8))
        rim = (core < .1) & (a > .1)
        fg = ((core - .78) / .17).clip(0,1)
    bg = ((.14 - a) / .13).clip(0, 1)
    mf, mb = mean(fg), mean(bg)
    support = (np.minimum(mf, mb) * 22).clip(0, 1)
    cf, cb = np.maximum(mf, 1e-5), np.maximum(mb, 1e-5)
    score = np.zeros_like(a)
    target = np.zeros_like(a)
    layers = []
    for i, name in enumerate("rgb"):
        c = rgb[:, :, i].astype(np.float32)
        f, b = mean(c * fg) / cf, mean(c * bg) / cb
        layers.append((c, f, b))
        if not refine or opt.channel not in ("auto", name):
            continue
        delta = f - b
        # Suppress unstable channels, especially textured outdoor backgrounds.
        noise = np.sqrt(np.maximum(0, mean(c*c*bg)/cb - b*b))
        contrast = np.abs(delta) - 2.5 * noise
        use = contrast > score
        est = (c - b) / np.where(np.abs(delta) < 1, 1, delta)
        target[use] = est[use]
        score[use] = contrast[use]
    if transparent:
        # Detect a baked-in white outline even when its alpha is fully opaque.
        light = np.min(rgb, axis=2).astype(np.float32)
        inner = np.maximum.reduce([f for c,f,b in layers])
        fringe = rim & (light > inner + 36) & (inner < 165) & (mf > .01)
        ratio = (255-light) / np.maximum(1,255-inner)
        a[fringe] *= 1 - (1-ratio[fringe]) * min(1,opt.despill/75)
    if refine:
        mix = ((score - 24) / 86).clip(0, 1) * support * (opt.strength / 100)
        # Bound changes around confident interior pixels and unrelated fine details.
        diff = target.clip(0, 1) - a
        a = a + mix * np.clip(diff, -.12 - .8*(1-a), .22 + .75*a)
        if white:
            # Long isolated strands can lie outside the local foreground window.
            c = rgb.min(axis=2).astype(np.float32)
            distant = cv2.boxFilter(fg*(c < 105), -1, (16*r+1,16*r+1))
            hair = (distant > .006) & (a < .91) & (c > 65)
            cap = ((253-c)/205).clip(0,1)
            a[hair] -= (opt.strength/100) * np.maximum(a[hair]-cap[hair],0)
    if opt.shift:
        op = cv2.erode if opt.shift < 0 else cv2.dilate
        a = op(a, np.ones((3,3), np.uint8), iterations=abs(opt.shift))
    if opt.feather:
        a = cv2.GaussianBlur(a, (0, 0), opt.feather)
    a = ((a - .012) / .976).clip(0, 1)
    out = rgb.copy()
    if opt.despill:
        for i, (c, f, b) in enumerate(layers):
            if transparent:
                # A transparent PNG is already unassociated. Do not subtract its background twice.
                change = (f-c) * (1-a) * (mf*12).clip(0,1)
            else:
                unmix = (c - (1-a)*b) / np.maximum(.08, a)
                weight = ((a-.08)/.5).clip(0,1)
                corrected = weight*unmix + (1-weight)*f
                change = (corrected - c) * support
                if refine and white:
                    estimate = 255 - (255-c)/np.maximum(.05,a)
                    change[hair] = np.minimum(0,estimate[hair]-c[hair])
            out[:, :, i] = np.rint(c + opt.despill/100 * change).clip(0,255).astype(np.uint8)
    return out, np.rint(a*255).astype(np.uint8)


def clean_hair(rgba, original, strength, spill, adjust_gaps):
    """Estimate local hair and backdrop colours, then unmix only matching fringes."""
    alpha = rgba[:,:,3]
    x, y, w, h = cv2.boundingRect((alpha > 128).astype(np.uint8))
    if min(w,h) < 8:
        return
    # Bound the statistics grid. Apply the estimates at the original resolution.
    span = min(w,h)
    pad = max(3,round(.08*span))
    top = max(0,y-pad)
    crop = np.s_[top:y+round(.45*h), max(0,x-pad):x+w+pad]
    region = rgba[crop]
    height, width = region.shape[:2]
    scale = min(1, 960/max(width,height))
    size = max(1,round(width*scale)),max(1,round(height*scale))
    sample = cv2.resize(region,size,interpolation=cv2.INTER_NEAREST)
    source = cv2.resize(original[crop],size,interpolation=cv2.INTER_NEAREST)
    colors = source[:,:,:3].astype(np.float32)
    a = sample[:,:,3]
    radius = max(2,round(.035*span*scale))

    def mean(values, factor=2):
        return cv2.boxFilter(values,-1,(2*factor*radius+1,)*2)

    def weighted_rgb(rgb, mask, factor=2):
        weights = mask.astype(np.float32)
        count = mean(weights,factor)
        values = mean(rgb*weights[:,:,None],factor)
        return values / np.maximum(1e-6,count[:,:,None]), count

    if spill == "auto":
        # Transparent PNG pixels have no reliable record of the old backdrop.
        known = (a < 12) & (source[:,:,3] >= 250)
        coloured = known & (np.ptp(colors,axis=2) >= 30)
        if coloured.sum() < max(5,known.sum()*.12):
            return
        # A broad reference reaches inside flyaway strands. Prefer the smaller
        # window where enough clean background is visible (including gradients).
        far, density = weighted_rgb(colors,coloured,4)
        near, local = weighted_rgb(colors,coloured)
        bg = far + (near-far)*(local*12).clip(0,1)[:,:,None]
        support = (density*30).clip(0,1) * ((np.ptp(bg,axis=2)-22)/20).clip(0,1)
        # On a colour boundary the mean can be grey even when both sides
        # are saturated. Use the closest reliable sample in that case.
        scatter = mean(np.sum(colors**2,axis=2)*coloured,4)/np.maximum(density,1e-6)
        variance = np.maximum(0,scatter-np.sum(far**2,axis=2))/3
        noise = np.sqrt(variance)
        support *= ((34-noise)/17).clip(0,1)
        if (noise > 17).any():
            dist,labels = cv2.distanceTransformWithLabels(
                (~coloured).astype(np.uint8),cv2.DIST_L2,5,labelType=cv2.DIST_LABEL_PIXEL)
            palette = np.zeros((labels.max()+1,3),np.float32)
            palette[labels[coloured]] = colors[coloured]
            closest = palette[labels]
            reliability = ((np.ptp(closest,axis=2)-32)/35).clip(0,1)
            reliability *= (3.8-dist/radius).clip(0,1)
            use = (noise > 17) & (reliability > support)
            bg[use] = closest[use]
            support[use] = reliability[use]
            # At a sharp boundary the closest pixel may be on the wrong
            # side. Try samples along the two axes and keep the matching hue.
            mixed = (noise > 17) & (a > 0) & (np.ptp(colors,axis=2) > 24)
            def unit_chroma(v):
                c = v-v.mean(axis=1,keepdims=True)
                return c/np.maximum(1,np.linalg.norm(c,axis=1,keepdims=True))
            raw_hue = unit_chroma(colors[mixed])
            for axis in ((8*radius+1,1),(1,8*radius+1)):
                mask = coloured.astype(np.float32)
                mass = cv2.boxFilter(mask,-1,axis)[mixed]
                candidate = cv2.boxFilter(colors*mask[:,:,None],-1,axis)[mixed]
                candidate /= np.maximum(1e-6,mass[:,None])
                score = (unit_chroma(candidate)*raw_hue).sum(axis=1)
                current = (unit_chroma(bg[mixed])*raw_hue).sum(axis=1)
                better = ((mass > .08) & (np.ptp(candidate,axis=1) > 40)
                          & (score > .90) & (score > current+.1))
                selected = mixed.copy()
                selected[mixed] = better
                bg[selected] = candidate[better]
                support[selected] = 1
    else:
        bg = np.broadcast_to(np.frombuffer(bytes.fromhex(spill),np.uint8).astype(np.float32),colors.shape)
        support = np.ones_like(a,np.float32)
    if not support.any():
        return

    depth = cv2.distanceTransform((a > 180).astype(np.uint8),cv2.DIST_L2,5)
    rgb = sample[:,:,:3].astype(np.float32)
    core = ((depth > radius*.55) & (a > 245) & (rgb.mean(axis=2) < 150)
            & (np.ptp(rgb,axis=2) < 48))
    hair, density = weighted_rgb(rgb,core)
    # Sparse flyaways can be several radii away from any fully opaque hair.
    wide, abundance = weighted_rgb(rgb,core,4)
    sparse = (density < .029) & (abundance > density) & (a < 230)
    hair[sparse] = wide[sparse]
    density[sparse] = abundance[sparse]
    support *= (density*35).clip(0,1) * ((1.45-depth/radius)*1.6).clip(0,1)
    # Narrow the active region below the crown to protect ears and eyewear.
    level = (np.arange(len(a))[:,None]/scale + top-y)/h
    support *= ((.37-level)/.09).clip(0,1)
    side = ((level-.21)/.06).clip(0,1)
    support *= 1-side*(1-(1.1-depth/radius*2).clip(0,1))
    if not support.any():
        return
    weight = cv2.resize(support,(width,height))
    aa = region[:,:,3]
    idx = (weight > .001) & (aa > 0)
    if not idx.any():
        return
    backdrop = cv2.resize(bg,(width,height))[idx]
    inner = cv2.resize(hair,(width,height))[idx]
    pixels = region[idx,:3].astype(np.float32)
    raw = original[crop][idx,:3].astype(np.float32)

    def chroma(values):
        return values-values.mean(axis=1,keepdims=True)

    def dot(v1,v2):
        return np.einsum("ij,ij->i",v1,v2)

    # Project the colour mismatch onto the local hair-to-background direction.
    # The calculation is symmetric in RGB, including cyan, magenta and yellow.
    tint = chroma(inner)
    direction = chroma(backdrop)-tint
    length = np.maximum(1,np.sqrt(dot(direction,direction)))
    unit = direction/length[:,None]
    excess = chroma(pixels)-tint
    along = dot(excess,unit)
    raw_amount = dot(chroma(raw)-tint,unit)
    similarity = along/np.maximum(1,np.sqrt(dot(excess,excess)))
    confidence = ((similarity-.45)/.4).clip(0,1) * ((along-1.5)/8).clip(0,1)
    if spill == "auto":
        # Subtraction may already have overshot and produced a complementary hue.
        # Only undo it when the original actually contained the backdrop colour.
        reverse = ((-similarity-.65)/.3).clip(0,1) * ((-along-3)/10).clip(0,1)
        confidence = np.maximum(confidence,reverse*(raw_amount/15).clip(0,1))
    chromatic = ((np.ptp(backdrop,axis=1)-5)/12).clip(0,1)
    mix = weight[idx]*confidence*chromatic*min(1,strength/75)
    # Warm skin at the temples can project strongly onto red and orange keys.
    red,green,blue = raw.T
    warm = (red > green+9) & (green > blue+3) & (red > 75)
    lower = np.where(idx)[0]
    temples = (lower + top-y) > .21*h
    mix[warm & temples & (aa[idx] > 100)] = 0
    # Give the least contaminated channels more weight when estimating lightness.
    low = np.maximum(.12,.85-unit)
    light = dot(pixels-tint,low)/low.sum(axis=1)
    target = light[:,None]+tint
    region[idx,:3] = np.rint(pixels+(target-pixels)*mix[:,None]).clip(0,255).astype(np.uint8)

    if not adjust_gaps or spill != "auto":
        return
    # In nearly pure backdrop between strands, cap coverage according to how
    # much light was absorbed. Do not erode the silhouette or an existing PNG.
    fraction = raw_amount/np.maximum(26,length)
    bright = np.maximum(0,backdrop-inner)
    denom = dot(bright,bright)
    absorption = dot(backdrop-raw,bright)/np.maximum(1,denom)
    cap = (1.25*absorption+.018).clip(0,1)
    gap = mix*((fraction-.38)/.45).clip(0,1)*((denom-1600)/3600).clip(0,1)
    old = aa[idx].astype(np.float32)
    aa[idx] = np.rint(old-gap*np.maximum(0,old-255*cap)).astype(np.uint8)


def cut(source, opt=Options(), stop=None):
    def checkpoint():
        if stop is not None and stop.is_set():
            raise InterruptedError("已取消")
    checkpoint()
    arr = np.asarray(source)
    h, w = arr.shape[:2]
    if min(h, w) < 8:
        raise ValueError("图片短边不足 8 像素")
    rgb = np.ascontiguousarray(arr[:, :, :3])
    original = arr[:, :, 3]
    transparent = original.min() < 250
    if not original.max():
        raise ValueError("原图完全透明")
    method = opt.method
    if method == "auto":
        method = "alpha" if transparent else "channel"
    if method == "alpha":
        if not transparent:
            raise ValueError("原图无透明区域，请改用智能精修")
        a = original.astype(np.float32) / 255
    else:
        if transparent:
            matte = Image.new("RGB", source.size, (235, 238, 240))
            matte.paste(source, mask=source.getchannel("A"))
            rgb = np.array(matte)
        a = key_alpha(rgb, opt.tolerance) if method == "color" else model_alpha(rgb)
        checkpoint()
        if method == "channel":
            a = portrait_edges(a)
        if transparent:
            a = np.minimum(a, original.astype(np.float32) / 255)
            if method != "channel":
                rgb = np.ascontiguousarray(arr[:, :, :3])
    if a.max() < .08 or a.min() > .98:
        raise ValueError("无法分离前景和背景，请切换方案或调整容差")
    straight_alpha = transparent and method != "channel"
    radius = max(5 if straight_alpha else 3, min(32, round(min(w,h)*.013)))
    white = np.mean(np.min(rgb[:max(1,h//32)],axis=2) > 248) > .93
    overlap = 8*radius + abs(opt.shift) + round(opt.feather*5) + 3
    # Overlapping strips keep the RGB statistics bounded on large photographs.
    step = max(128, 900000 // w)
    result = np.empty_like(arr)
    for y in range(0, h, step):
        checkpoint()
        top, end = max(0, y-overlap), min(h, y+step+overlap)
        c, mask = local_matte(rgb[top:end], a[top:end], opt, radius,
                              method == "channel", straight_alpha, white)
        crop = slice(y-top, min(h, y+step)-top)
        result[y:y+step, :, :3] = c[crop]
        result[y:y+step, :, 3] = mask[crop]
    if transparent:
        np.minimum(result[:,:,3], original, out=result[:,:,3])
    checkpoint()
    if opt.despill and opt.spill != "off":
        adjust_gaps = method == "channel" and not transparent and not opt.shift and not opt.feather
        clean_hair(result,arr,opt.despill,opt.spill,adjust_gaps)
    return Image.fromarray(result), method


def paint(result, source, strokes=(), trimap=None):
    if not strokes and trimap is None:
        return result
    hints = Image.new("L", result.size, 128)
    if trimap is not None:
        if trimap.size != result.size:
            raise ValueError("提示蒙版尺寸必须与正向原图一致")
        hints = trimap.convert("L")
    draw = ImageDraw.Draw(hints)
    for value, width, points in strokes:
        r = width // 2
        draw.line(points, fill=value, width=width, joint="curve")
        for x, y in (points[0], points[-1]):
            draw.ellipse((x-r,y-r,x+r,y+r), fill=value)
    copy = result.copy()
    copy.paste(source, mask=hints.point(lambda v: 255 if v >= 250 else 0))
    copy.paste((0,0,0,0), (0,0,*copy.size), hints.point(lambda v: 255 if v <= 5 else 0))
    return copy


def export(result, src, folder, masks=False, background=None):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stem = src.stem + "_抠图"
    for i in range(1, 100000):
        name = stem if i == 1 else f"{stem}_{i}"
        path = folder / (name + ".png")
        mask = folder / "蒙版" / path.name
        flat = folder / "换底" / path.name
        if path.exists() or (masks and mask.exists()) or (background and flat.exists()):
            continue
        try:
            file = path.open("xb")
        except FileExistsError:
            continue
        with file:
            result.save(file, format="PNG", compress_level=3)
        if masks:
            mask.parent.mkdir(exist_ok=True)
            with mask.open("xb") as file:
                result.getchannel("A").save(file, format="PNG")
        if background:
            flat.parent.mkdir(exist_ok=True)
            im = Image.new("RGB", result.size, background)
            im.paste(result, mask=result.getchannel("A"))
            with flat.open("xb") as file:
                im.save(file, format="PNG", compress_level=3)
        return path
    raise FileExistsError("重名文件过多，请更换输出目录")
