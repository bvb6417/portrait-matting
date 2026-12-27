"""Tk workstation. Workers never touch Tcl objects."""
import os
import re
import queue
import threading
import tkinter as tk
from tkinter import ttk, filedialog, colorchooser
from pathlib import Path

import tkwebui as ui
from tkinterdnd2 import TkinterDnD, DND_FILES
from PIL import Image, ImageTk

from matte import ASSETS, METHODS, Options, inputs, read, cut, paint, export

COLORS = {"白色": "#FFFFFF", "蓝色": "#438EDB", "红色": "#D82424", "淡蓝": "#E5ECF2"}
HEX_ERROR = "请填写六位十六进制底色，例如 #E5ECF2"
CHANNELS = {"自动": "auto", "红 R": "r", "绿 G": "g", "蓝 B": "b"}
SPILL = {"自动取色":"auto", "关闭修正":"off"}


class Studio:
    def __init__(self, root, folder, opt, masks, bg):
        self.root = root
        root.title("人像抠图")
        root.withdraw()
        ui.apply_theme(root, accent="#146bda", accent_hover="#125bb8")
        self.unit = root.winfo_fpixels("1i")/96
        px = self.px
        width, height, x, y = ui.initial_window_bounds(root,px(1200),px(790))
        root.geometry(f"{width}x{height}+{x}+{y}")
        root.minsize(min(width,px(975)),min(height,px(630)))
        self.files, self.edits = [], {}
        self.current = self.source = self.base = self.result = None
        self.zoom, self.dx, self.dy = 1, 0, 0
        self.gen = 0
        self.events = queue.SimpleQueue()
        self.stop = threading.Event()
        self.preview_stop = threading.Event()
        self.busy = False
        self.pending = self.refresh = self.drawing = None
        self.folder = folder
        self.status = tk.StringVar(value="滚轮缩放    Ctrl + O 打开    Ctrl + S 导出")
        self.view = tk.StringVar(value="结果")
        self.tool = tk.StringVar(value="移动")
        self.bg = tk.StringVar(value="淡蓝")
        self.mask = tk.BooleanVar(value=masks)
        self.savebg = tk.BooleanVar(value=bool(bg))
        self.custom_hex = tk.StringVar(value=bg or "#E5ECF2")
        self.preview_color = (bg or COLORS["淡蓝"]).upper()
        if bg:
            self.bg.set(next((k for k,v in COLORS.items() if v == self.preview_color),"自定义"))
        self.method = tk.StringVar(value=METHODS[opt.method])
        self.channel = tk.StringVar(value=next(k for k,v in CHANNELS.items() if v == opt.channel))
        self.spill = opt.spill
        self.spill_label = tk.StringVar(value=self.spill_name())
        self.sliders = {}
        self.reverse = False
        self.build(opt)
        root.drop_target_register(DND_FILES)
        root.dnd_bind("<<Drop>>", self.drop)
        root.bind("<Control-o>",lambda e:self.choose())
        root.bind("<Control-s>",lambda e:self.save("current"))
        root.bind("<Control-z>",lambda e:self.undo())
        root.bind("<Escape>",lambda e:self.cancel(),add="+")
        root.protocol("WM_DELETE_WINDOW",self.close)
        root.after(35,self.poll)

    def px(self, v):
        return round(v*self.unit)

    def build(self,opt):
        px = self.px
        r = self.root
        bar = ttk.Frame(r,padding=(px(14),px(6),px(8),px(6)))
        bar.pack(fill="x")
        icon = ASSETS/"人像抠图.ico"
        if icon.is_file():
            if os.name=="nt":
                r.iconbitmap(default=str(icon))
            with Image.open(icon) as im:
                self.logo = ImageTk.PhotoImage(im.resize((px(23),px(23)),Image.Resampling.LANCZOS))
        title = ttk.Label(bar,text="  人像抠图",font=("Microsoft YaHei UI",11,"bold"),
                          image=getattr(self,"logo",""),compound="left")
        title.pack(side="left",padx=(0,px(22)))
        self.chrome = ui.WindowChrome(r,bar,[bar,title],on_close=self.close)
        for name,cmd in [("＋ 图片",self.choose),("文件夹",self.directory)]:
            ttk.Button(bar,text=name,command=cmd,takefocus=False).pack(side="left",padx=3)
        ttk.Button(bar,text="打开输出目录 ↗",style="Quiet.TButton",command=self.open_folder).pack(side="right")
        ttk.Separator(r).pack(fill="x")
        foot = ttk.Frame(r,padding=(px(12),px(6)))
        foot.pack(side="bottom",fill="x")
        self.cancel_button = ttk.Button(foot,text="取消",command=self.cancel,width=6,state="disabled")
        self.cancel_button.pack(side="right")
        self.progress = ttk.Progressbar(foot,length=px(140))
        self.progress.pack(side="right",padx=px(12))
        ttk.Label(foot,textvariable=self.status,style="Muted.TLabel",anchor="w").pack(fill="both",expand=True)
        ttk.Separator(r).pack(side="bottom",fill="x")
        left = ttk.Frame(r,width=px(206),padding=(px(8),px(10)))
        left.pack(side="left",fill="y")
        left.pack_propagate(False)
        self.list_title = ttk.Button(left,text="照片   0   ↑",style="Quiet.TButton",command=self.sort)
        self.list_title.pack(fill="x")
        self.listbox = tk.Listbox(left,selectmode="extended",activestyle="none",exportselection=False,
                                 highlightthickness=0,bd=0,font=("Microsoft YaHei UI",10),
                                 fg="#374359",bg="white",selectbackground="#e6f0ff",selectforeground="#155fc0")
        scroll = ui.AutoScrollbar(left,orient="vertical",command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y")
        self.listbox.pack(fill="both",expand=True,pady=px(6))
        self.listbox.bind("<<ListboxSelect>>",self.select)
        self.listbox.bind("<Control-a>",self.all)
        self.listbox.bind("<Delete>",self.remove)
        self.listbox.bind("<Double-1>",lambda e:os.startfile(self.current) if self.current else None)
        self.listbox.bind("<Button-3>",self.menu)
        ttk.Separator(r,orient="vertical").pack(side="left",fill="y")
        side = ttk.Frame(r,width=px(274))
        side.pack(side="right",fill="y")
        side.pack_propagate(False)
        ttk.Separator(r,orient="vertical").pack(side="right",fill="y")
        pad = px(14)
        buttons = ttk.Frame(side,padding=(pad,px(5),pad,px(12)))
        buttons.pack(side="bottom",fill="x")
        self.save_button = ttk.Button(buttons,text="导出当前 PNG",style="Primary.TButton",
                                      command=lambda:self.save("current"))
        self.save_button.pack(fill="x",pady=4)
        line = ttk.Frame(buttons)
        line.pack(fill="x")
        for name,mode in [("导出所选","selected"),("导出全部","all")]:
            ttk.Button(line,text=name,command=lambda m=mode:self.save(m)).pack(side="left",fill="x",expand=True,padx=1)
        settings = ttk.Frame(side,padding=(pad,px(10),pad,0))
        settings.pack(fill="both",expand=True)
        row = ttk.Frame(settings)
        row.pack(fill="x")
        ttk.Label(row,text="抠图方案",font=("Microsoft YaHei UI",10,"bold")).pack(side="left")
        ttk.Button(row,text="重置",style="Quiet.TButton",command=self.reset,width=5).pack(side="right")
        self.methods = ttk.Combobox(settings,textvariable=self.method,values=list(METHODS.values()),state="readonly")
        self.methods.pack(fill="x",pady=(3,px(9)))
        self.methods.bind("<<ComboboxSelected>>",self.changed)
        self.channel_row = ttk.Frame(settings)
        ttk.Label(self.channel_row,text="颜色通道").pack(side="left")
        ch = ttk.Combobox(self.channel_row,textvariable=self.channel,values=list(CHANNELS),state="readonly",width=8)
        ch.pack(side="right")
        ch.bind("<<ComboboxSelected>>",self.changed)
        self.params = ttk.Frame(settings)
        self.params.pack(fill="x")
        self.groups = {}
        for key, label, lo, hi, step in [
                ("strength","通道强度",0,100,1),("tolerance","背景容差",1,160,1),
                ("despill","去边色",0,100,1),("shift","收缩 / 扩展  ·  px",-8,8,1),
                ("feather","羽化  ·  px",0,8,.1)]:
            block = self.groups[key] = ttk.Frame(self.params)
            header = ttk.Frame(block)
            header.pack(fill="x")
            ttk.Label(header,text=label,style="Muted.TLabel").pack(side="left")
            if key == "despill":
                self.spill_choice = ttk.Combobox(header,textvariable=self.spill_label,
                                                 values=["自动取色","指定底色…","关闭修正"],
                                                 state="readonly",width=11)
                self.spill_choice.pack(side="right")
                self.spill_choice.bind("<<ComboboxSelected>>",self.choose_spill)
                ui.Tooltip(self.spill_choice,"按发丝附近的原底色去色。也可以按住 Ctrl 单击图片取色。")
            v = tk.DoubleVar(value=getattr(opt,key))
            s = self.sliders[key] = ui.ValueSlider(block,from_=lo,to=hi,step=step,variable=v,command=self.changed)
            s.pack(fill="x")
        self.layout_method()
        ttk.Separator(settings).pack(fill="x",pady=px(10))
        ttk.Checkbutton(settings,text="另存灰度蒙版",variable=self.mask).pack(anchor="w")
        ttk.Checkbutton(settings,text="另存当前底色图",variable=self.savebg).pack(anchor="w",pady=px(3))
        self.location = ttk.Button(settings,text="更改目录  ·  "+self.folder.name,command=self.output,style="Quiet.TButton")
        self.location.pack(fill="x")
        ui.Tooltip(self.location,lambda:str(self.folder))
        center = ttk.Frame(r)
        center.pack(fill="both",expand=True)
        views = ttk.Frame(center,padding=(px(10),px(8)))
        views.pack(fill="x")
        self.views = ui.SegmentedControl(views,[(s,s) for s in ("原图","结果","蒙版")],self.view,self.render)
        self.views.pack(side="left")
        self.background = ttk.Combobox(views,textvariable=self.bg,values=[*COLORS,"自定义"],state="readonly",width=7)
        self.background.pack(side="right")
        self.background.bind("<<ComboboxSelected>>",self.change_background)
        self.bg_caption = ttk.Label(views,text="预览底色  ",style="Muted.TLabel")
        self.hex_entry = ttk.Entry(views,textvariable=self.custom_hex,width=9)
        ui.Tooltip(self.hex_entry,"六位十六进制色号，例如 #E5ECF2")
        self.custom_hex.trace_add("write",self.update_hex)
        self.change_background()
        tools = ttk.Frame(center,padding=(px(8),px(8)))
        tools.pack(side="bottom",fill="x")
        self.tools = ui.SegmentedControl(tools,[(s,s) for s in ("移动","保留","擦除")],self.tool,self.tool_changed)
        self.tools.pack(side="left")
        self.brush = tk.IntVar(value=18)
        spin = ttk.Spinbox(tools,from_=1,to=400,textvariable=self.brush,width=4)
        spin.pack(side="left",padx=px(6))
        ui.Tooltip(spin,"画笔直径（原图像素）")
        self.undo_btn = ttk.Button(tools,text="↶",command=self.undo,width=3,style="Quiet.TButton")
        self.undo_btn.pack(side="left")
        ui.Tooltip(self.undo_btn,"撤销一笔  Ctrl+Z")
        self.fit_btn = ttk.Button(tools,text="适应",width=5,command=self.fit)
        self.fit_btn.pack(side="right")
        self.ratio = ttk.Label(tools,text="",style="Muted.TLabel")
        self.ratio.pack(side="right",padx=px(8))
        self.canvas = c = tk.Canvas(center,bg="#f2f4f8",highlightthickness=0,bd=0)
        c.pack(fill="both",expand=True)
        self.photo_id = c.create_image(0,0,anchor="nw")
        self.hint = c.create_text(0,0,text="拖入照片或文件夹",font=("Microsoft YaHei UI",13),fill="#8391a6")
        c.bind("<Configure>", self.redraw)
        c.bind("<MouseWheel>",self.wheel)
        c.bind("<ButtonPress-1>",self.press)
        c.bind("<Control-ButtonPress-1>",self.sample_spill)
        c.bind("<B1-Motion>",self.move)
        c.bind("<ButtonRelease-1>",self.release)
        c.bind("<Motion>",self.cursor)
        c.bind("<Leave>",lambda e:c.delete("brush"))

    def layout_method(self):
        channel = self.method.get() in (METHODS["auto"],METHODS["channel"])
        if channel:
            self.channel_row.pack(fill="x",before=self.params,pady=(0,4))
        else:
            self.channel_row.pack_forget()
        for key, group in self.groups.items():
            group.pack_forget()
            if key == "strength" and not channel:
                continue
            if key == "tolerance" and self.method.get() != METHODS["color"]:
                continue
            group.pack(fill="x",pady=self.px(3))

    def spill_name(self):
        return next((k for k,v in SPILL.items() if v==self.spill),"#"+self.spill)

    def choose_spill(self,event=None):
        label = self.spill_label.get()
        if label in SPILL:
            self.spill = SPILL[label]
        else:
            initial = "#"+self.spill if self.spill not in SPILL.values() else "#808080"
            _,color = colorchooser.askcolor(initial,parent=self.root,title="选择原照片的背景色")
            if not color:
                self.spill_label.set(self.spill_name())
                return
            self.spill = color[1:].upper()
        self.spill_label.set(self.spill_name())
        self.changed()

    def sample_spill(self,e):
        if self.result is None:
            return "break"
        x,y = self.point(e)
        if 0 <= x < self.source.width and 0 <= y < self.source.height:
            r,g,b,a = self.source.getpixel((x,y))
            if a < 10:
                self.status.set("此处原图已透明，请选有残色的发丝或手动指定原底色")
                return "break"
            self.spill = f"{r:02X}{g:02X}{b:02X}"
            self.spill_label.set(self.spill_name())
            self.changed()
        return "break"

    def options(self):
        method = next(k for k,v in METHODS.items() if v == self.method.get())
        return Options(method,CHANNELS[self.channel.get()],spill=self.spill,**{
            k:s.get() if k=="feather" else int(s.get()) for k,s in self.sliders.items()})

    def reset(self):
        self.method.set(METHODS["auto"])
        self.channel.set("自动")
        self.spill = "auto"
        self.spill_label.set(self.spill_name())
        for k,s in self.sliders.items():
            s.set(getattr(Options(),k))
        self.changed()

    def choose(self):
        self.add(filedialog.askopenfilenames(parent=self.root,filetypes=[("照片","*.jpg *.png *.jpeg *.webp *.bmp *.tif *.tiff *.jfif")]))

    def directory(self):
        f = filedialog.askdirectory(parent=self.root)
        if f:
            self.add([f])

    def output(self):
        f = filedialog.askdirectory(parent=self.root)
        if f:
            self.folder = Path(f)
            self.location.configure(text="更改目录  ·  "+self.folder.name)

    def open_folder(self):
        try:
            self.folder.mkdir(exist_ok=True,parents=True)
            os.startfile(self.folder)
        except OSError as e:
            self.status.set(str(e))

    def drop(self, event):
        self.add(self.root.tk.splitlist(event.data))
        return "copy"

    def change_background(self,event=None):
        if self.bg.get()=="自定义":
            self.bg_caption.pack_forget()
            self.hex_entry.pack(side="right",padx=(0,self.px(6)))
            if event:
                self.hex_entry.focus_set()
                self.hex_entry.selection_range(0,"end")
            self.update_hex()
        else:
            self.hex_entry.pack_forget()
            self.bg_caption.pack(side="right")
            self.preview_color = COLORS[self.bg.get()]
            if self.status.get()==HEX_ERROR:
                self.status.set("当前底色  "+self.preview_color)
            if hasattr(self,"canvas"):
                self.render()

    def update_hex(self,*_):
        value = self.custom_hex.get().strip()
        if not re.fullmatch(r"#?[0-9a-fA-F]{6}",value):
            self.hex_entry.state(["invalid"])
            return
        self.hex_entry.state(["!invalid"])
        if self.bg.get()=="自定义":
            self.preview_color = "#"+value.lstrip("#").upper()
            if self.status.get()==HEX_ERROR:
                self.status.set("当前底色  "+self.preview_color)
            if hasattr(self,"canvas"):
                self.render()

    def add(self,paths):
        items = list(inputs(paths))
        if not items:
            if paths:
                self.status.set("未找到支持的照片")
            return
        self.files = sorted(set(self.files+items),key=lambda p:p.name.lower(),reverse=self.reverse)
        self.relist([items[0]])

    def relist(self,selected):
        lb = self.listbox
        lb.delete(0,"end")
        self.list_title.configure(text=f"照片   {len(self.files)}   "+("↓" if self.reverse else "↑"))
        for i,p in enumerate(self.files):
            lb.insert("end","  "+p.name)
            if p in selected:
                lb.selection_set(i)
        if lb.curselection():
            i = lb.curselection()[0]
            lb.activate(i)
            lb.see(i)
        self.select()

    def selected(self):
        return [self.files[i] for i in self.listbox.curselection()]

    def sort(self):
        self.reverse = not self.reverse
        sel = self.selected()
        self.files.reverse()
        self.relist(sel)

    def all(self,event=None):
        self.listbox.selection_set(0,"end")
        self.select()
        return "break"

    def remove(self,event=None):
        sel = self.selected()
        self.files = [p for p in self.files if p not in sel]
        self.relist(self.files[:1])

    def menu(self,e):
        i = self.listbox.nearest(e.y)
        if i < 0:
            return
        if i not in self.listbox.curselection():
            self.listbox.selection_clear(0,"end")
            self.listbox.selection_set(i)
            self.select()
        menu = tk.Menu(self.root,tearoff=False)
        menu.add_command(label="导出所选",command=lambda:self.save("selected"))
        menu.add_command(label="从列表移除",command=self.remove)
        menu.tk_popup(e.x_root,e.y_root)

    def select(self,event=None):
        sel = self.selected()
        f = self.current if self.current in sel else next(iter(sel),None)
        if f == self.current:
            return
        self.current = f
        self.base = self.source = self.result = None
        self.drawing = None
        self.fit()
        self.changed()

    def changed(self,*_):
        if not _ or isinstance(_[0],tk.Event):
            self.layout_method()
        self.gen += 1
        self.preview_stop.set()
        if self.pending:
            self.root.after_cancel(self.pending)
            self.pending = None
        if self.current:
            self.pending = self.root.after(160,self.preview)

    def preview(self):
        self.pending = None
        if not self.current:
            return
        self.todo = self.gen,self.current,self.options()
        self.start_preview()

    def start_preview(self):
        if getattr(self,"computing",False) or not getattr(self,"todo",None) or self.busy:
            return
        gen,f,opt = self.todo
        self.todo = None
        if gen != self.gen:
            return
        self.computing = True
        stop = self.preview_stop = threading.Event()
        self.status.set("正在处理  "+f.name)
        self.cancel_button.configure(state="normal")
        self.progress.configure(mode="indeterminate")
        self.progress.start(15)
        def run():
            try:
                src = read(f)
                base,method = cut(src,opt,stop)
                self.events.put(("preview",gen,(src,base,method),None))
            except Exception as e:
                self.events.put(("preview",gen,None,str(e)))
        threading.Thread(target=run,daemon=True).start()

    def poll(self):
        while not self.events.empty():
            kind,n,value,err = self.events.get()
            if kind == "preview":
                self.computing = False
                if not self.busy:
                    self.finish_bar()
                if n == self.gen:
                    if err:
                        self.status.set(err)
                        self.base = self.result = None
                        self.render()
                    else:
                        self.source,self.base,method = value
                        self.update_result()
                        self.status.set(f"{self.current.name}     {self.source.width} × {self.source.height}     {METHODS[method]}")
                self.start_preview()
            elif kind == "progress":
                self.progress.configure(value=n)
                self.status.set(value)
            elif kind == "done":
                self.busy = False
                self.finish_bar()
                self.status.set(value)
                self.start_preview()
        self.root.after(35,self.poll)

    def finish_bar(self):
        self.progress.stop()
        self.progress.configure(mode="determinate",value=0)
        self.cancel_button.configure(state="disabled")

    def save(self,which):
        if self.busy:
            return
        chosen = {"current":[self.current] if self.current else [],"selected":self.selected(),"all":self.files[:]}[which]
        if not chosen:
            self.status.set("请先选择照片")
            return
        bg = self.preview_color if self.savebg.get() else None
        if bg and self.bg.get()=="自定义" and self.hex_entry.instate(["invalid"]):
            self.status.set(HEX_ERROR)
            self.hex_entry.focus_set()
            return
        opt, folder, masks = self.options(), self.folder, self.mask.get()
        strokes = {p:list(self.edits.get(p,[])) for p in chosen}
        self.stop.clear()
        self.busy = True
        self.progress.stop()
        self.progress.configure(mode="determinate",maximum=len(chosen),value=0)
        self.cancel_button.configure(state="normal")
        self.status.set(f"正在导出  0 / {len(chosen)}")
        def run():
            count,errors,last = 0,[],""
            for i,f in enumerate(chosen):
                if self.stop.is_set():
                    break
                try:
                    src = read(f)
                    result = cut(src,opt,self.stop)[0]
                    if self.stop.is_set():
                        break
                    last = export(paint(result,src,strokes[f]),f,folder,masks,bg)
                    count += 1
                except InterruptedError:
                    if self.stop.is_set():
                        break
                    errors.append(f"{f.name}  文件读写中断")
                except Exception as e:
                    errors.append(f"{f.name}  {e}")
                self.events.put(("progress",i+1,f"正在导出  {i+1} / {len(chosen)}    {f.name}",None))
            msg = ("已停止，" if self.stop.is_set() else "") + f"已导出 {count} 张    "
            msg += f"{len(errors)} 张失败    {errors[0]}" if errors else str(last if count==1 else folder)
            self.events.put(("done",0,msg,None))
        threading.Thread(target=run,daemon=True).start()

    def cancel(self):
        if self.busy:
            self.stop.set()
            self.status.set("正在停止导出…")
        else:
            self.gen += 1
            self.preview_stop.set()
            self.todo = None
            if self.pending:
                self.root.after_cancel(self.pending)
                self.pending = None
            self.status.set("预览已取消")
            self.finish_bar()

    def close(self):
        if self.busy:
            self.cancel()
            self.root.after(75,self.close)
        else:
            self.root.withdraw()
            self.chrome.detach()
            self.root.destroy()

    def fit(self):
        self.zoom,self.dx,self.dy = 1,0,0
        self.render()

    def redraw(self,*_):
        if self.refresh:
            self.root.after_cancel(self.refresh)
        self.refresh = self.root.after(24,self.render)

    def render(self,*_):
        self.refresh = None
        c = self.canvas
        w,h = c.winfo_width(),c.winfo_height()
        if self.result is None:
            c.itemconfigure(self.photo_id,image="")
            c.coords(self.hint,w//2,h//2)
            c.itemconfigure(self.hint,text="" if self.current else "拖入照片或文件夹")
            self.ratio.configure(text="")
            return
        if min(w,h)<10:
            return
        c.itemconfigure(self.hint,text="")
        im = self.source if self.view.get()=="原图" else self.result
        scale = self.scale = min((w-8)/im.width,(h-8)/im.height)*self.zoom
        self.ratio.configure(text=f"{scale:.0%}")
        iw,ih = max(1,round(im.width*scale)),max(1,round(im.height*scale))
        self.dx = max(-iw//2,min(iw//2,self.dx))
        self.dy = max(-ih//2,min(ih//2,self.dy))
        x,y = self.origin = ((w-iw)//2+int(self.dx),(h-ih)//2+int(self.dy))
        x0,y0,x1,y1 = max(0,x),max(0,y),min(w,x+iw),min(h,y+ih)
        box = ((x0-x)*im.width/iw,(y0-y)*im.height/ih,
               (x1-x)*im.width/iw,(y1-y)*im.height/ih)
        size = x1-x0,y1-y0
        if min(size)<1:
            return
        if self.view.get()=="蒙版":
            display = im.getchannel("A").resize(size,Image.Resampling.BILINEAR,box=box)
        else:
            work = im.resize(size,Image.Resampling.BILINEAR,box=box)
            display = Image.new("RGB",size,self.preview_color)
            display.paste(work,mask=work.getchannel("A"))
        photo = ImageTk.PhotoImage(display)
        c.coords(self.photo_id,x0,y0)
        c.itemconfigure(self.photo_id,image=photo)
        self.photo = photo

    def wheel(self,e):
        if self.result is None or self.drawing:
            return
        new = min(24,max(.25,self.zoom*(1.22 if e.delta>0 else 1/1.22)))
        factor = new/self.zoom
        self.zoom = new
        self.dx = factor*self.dx+(1-factor)*(e.x-self.canvas.winfo_width()/2)
        self.dy = factor*self.dy+(1-factor)*(e.y-self.canvas.winfo_height()/2)
        self.render()
        self.cursor(e)

    def tool_changed(self,value):
        self.canvas.delete("brush")
        self.canvas.configure(cursor="fleur" if value=="移动" else "crosshair")
        if value != "移动" and self.view.get()=="原图":
            self.view.set("结果")
            self.render()

    def diameter(self):
        try:
            return max(1,min(400,self.brush.get()))
        except tk.TclError:
            return 18

    def cursor(self,e):
        self.canvas.delete("brush")
        if self.tool.get()!="移动" and self.result is not None:
            rad = self.diameter()*self.scale/2
            self.canvas.create_oval(e.x-rad,e.y-rad,e.x+rad,e.y+rad,outline="#1673df",tags="brush")

    def point(self,e):
        return (int((e.x-self.origin[0])/self.scale),int((e.y-self.origin[1])/self.scale))

    def press(self,e):
        if self.result is None:
            return
        self.anchor = (e.x,e.y,self.dx,self.dy)
        if self.tool.get()!="移动":
            self.drawing = [self.point(e)]

    def move(self,e):
        if self.result is None or not hasattr(self,"anchor"):
            return
        x,y,dx,dy = self.anchor
        if self.drawing is None:
            self.dx,self.dy = dx+e.x-x,dy+e.y-y
            self.render()
        else:
            self.drawing.append(self.point(e))
            self.canvas.create_line(x,y,e.x,e.y,fill="#18a782" if self.tool.get()=="保留" else "#ed6b4e",
                                    width=max(1,self.diameter()*self.scale),capstyle="round",tags="ink")
            self.anchor = e.x,e.y,dx,dy
            self.cursor(e)

    def release(self,e):
        self.canvas.delete("ink")
        if self.drawing and self.result is not None:
            self.edits.setdefault(self.current,[]).append((255 if self.tool.get()=="保留" else 0,
                                                          self.diameter(),self.drawing))
            self.drawing = None
            self.update_result()

    def undo(self):
        if self.edits.get(self.current):
            self.edits[self.current].pop()
            self.update_result()

    def update_result(self):
        if self.base is not None:
            self.result = paint(self.base,self.source,self.edits.get(self.current,[]))
            self.render()


def launch(paths,folder,opt,masks,bg):
    ui.enable_dpi_awareness()
    root = TkinterDnD.Tk()
    app = Studio(root,folder,opt,masks,bg)
    ui.reveal_window(root)
    if paths:
        app.add(paths)
    root.mainloop()
