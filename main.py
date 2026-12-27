"""双击进入工作台。传入图片或目录时运行 CLI。"""
import sys
import argparse
import json
import re
from pathlib import Path

from matte import ROOT, METHODS, Options, inputs, read, cut, paint, export


def bounded(lo, hi, cast=int):
    def check(raw):
        v = cast(raw)
        if not lo <= v <= hi:
            raise argparse.ArgumentTypeError(f"允许范围 {lo} 到 {hi}")
        return v
    return check


def cli(argv):
    ap = argparse.ArgumentParser(description="人像抠图 · 默认输出原尺寸透明 PNG，重名自动编号")
    ap.add_argument("paths", nargs="*", help="文件或目录，可传多个，目录只处理本层")
    ap.add_argument("--gui", action="store_true", help="打开界面并加载输入")
    ap.add_argument("-o", "--out", type=Path, default=ROOT / "导出")
    ap.add_argument("-m", "--method", choices=METHODS, default="auto",
                    help=" / ".join(f"{k} {v}" for k,v in METHODS.items()))
    ap.add_argument("--channel", choices=["auto","r","g","b"], default="auto")
    ap.add_argument("--strength", type=bounded(0,100), default=80, help="通道混合 0–100")
    ap.add_argument("--despill", type=bounded(0,100), default=75, help="去边色 0–100")
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--spill", default="auto", metavar="auto|off|RRGGBB",
                       help="发丝去色，自动取样、关闭或指定原背景色，强度跟随 --despill")
    group.add_argument("--blue", choices=["auto","on","off"], help=argparse.SUPPRESS)
    ap.add_argument("--shift", type=bounded(-8,8), default=0, help="负数收边，正数扩边，原图像素")
    ap.add_argument("--feather", type=bounded(0,8,float), default=0, help="羽化半径，原图像素")
    ap.add_argument("--tolerance", type=bounded(1,160), default=28, help="纯色背景容差")
    ap.add_argument("--trimap", type=Path, help="单图提示蒙版，白保留、黑去除、中灰自动")
    ap.add_argument("--mask", action="store_true", help="同时保存灰度蒙版")
    ap.add_argument("--bg", help="另存换底图，六位 RGB 色号，如 E5ECF2")
    args = ap.parse_args(argv)
    if args.blue:
        args.spill = {"auto":"auto", "off":"off", "on":"3884D2"}[args.blue]
    if args.spill not in ("auto","off"):
        if not re.fullmatch(r"#?[0-9a-fA-F]{6}",args.spill):
            ap.error("--spill 需要 auto、off 或六位原背景色")
        args.spill = args.spill.lstrip("#").upper()
    opt = Options(**{k: getattr(args,k) for k in Options.__annotations__})
    if args.bg is not None and not re.fullmatch(r"#?[0-9a-fA-F]{6}",args.bg):
        ap.error("请提供六位 RGB 色号")
    bg = "#" + args.bg.lstrip("#") if args.bg else None
    if args.gui or not argv:
        if args.trimap:
            ap.error("--trimap 只用于命令行单图处理")
        from studio import launch
        launch(args.paths, args.out.resolve(), opt, args.mask, bg)
        return 0
    if not args.paths:
        ap.error("请传入文件或目录")
    files = []
    errors = 0
    for name in args.paths:
        group = list(inputs([name]))
        if not group:
            print(json.dumps(dict(input=name,error="没有可读的图片路径"),ensure_ascii=False),flush=True)
            errors += 1
        files.extend(group)
    files = list(dict.fromkeys(files))
    if args.trimap and len(files) != 1:
        ap.error("--trimap 需要恰好一张原图")
    for f in files:
        record = dict(input=str(f))
        try:
            src = read(f)
            result, used = cut(src, opt)
            if args.trimap:
                result = paint(result,src,trimap=read(args.trimap))
            dest = export(result, f, args.out.resolve(), args.mask, bg)
            record.update(output=str(dest), method=used, size=result.size)
        except Exception as e:
            record["error"] = str(e)
            errors += 1
        print(json.dumps(record,ensure_ascii=False),flush=True)
    return int(bool(errors))


if __name__ == "__main__":
    try:
        sys.exit(cli(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(130)
