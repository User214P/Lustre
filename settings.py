"""Lustre companion settings window."""
from __future__ import annotations
import ctypes, json, os, tkinter as tk
from tkinter import filedialog, messagebox
from pathlib import Path

ROOT=Path(__file__).resolve().parent
CONFIG=Path(os.environ.get("APPDATA") or ROOT)/"Lustre"/"config.json"
WM_APP_SETTINGS=0x8000+9
BG="#11121b"; PANEL="#1b1b29"; TILE="#252438"; TEXT="#f4f2fb"; MUTED="#a5a1bb"; ACCENT="#a995ff"
FONT="Segoe UI Semibold"
def load_brand_font():
    candidates=list((ROOT/"assets"/"fonts").glob("*")) if (ROOT/"assets"/"fonts").is_dir() else []
    for path in candidates:
        if path.suffix.lower() in (".ttf",".otf") and "merta" in path.name.lower():
            try:
                ctypes.windll.gdi32.AddFontResourceExW(str(path), 0x10, None)
                return "Merta Sans"
            except Exception:
                break
    return FONT
def read_config():
    data={"wheel_enabled":True,"output_dir":str(Path.home()/"Pictures"/"Lustre")}
    try:
        value=json.loads(CONFIG.read_text("utf-8-sig"))
        if isinstance(value,dict): data.update(value)
    except Exception: pass
    return data
def notify():
    try:
        u=ctypes.windll.user32; h=u.FindWindowW("LustreWindowClass","LustreHostWindow")
        if h: u.PostMessageW(h,WM_APP_SETTINGS,0,0)
    except Exception: pass
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.cfg = read_config()
        self.ui_font = load_brand_font()
        self.title("Lustre Settings"); self.geometry("860x590"); self.minsize(760,520); self.configure(bg=BG)
        self._build()
    def label(self,parent,text,size=10,color=TEXT):
        return tk.Label(parent,text=text,bg=parent.cget("bg"),fg=color,font=(self.ui_font,size))
    def button(self,parent,text,command,primary=False):
        return tk.Button(parent,text=text,command=command,relief="flat",bd=0,
            bg=ACCENT if primary else TILE,fg="#171522" if primary else TEXT,
            activebackground="#b9aaff",padx=16,pady=9,font=(self.ui_font,10),cursor="hand2")
    def _build(self):
        shell=tk.Frame(self,bg=BG); shell.pack(fill="both",expand=True,padx=24,pady=22)
        side=tk.Frame(shell,bg=PANEL,width=205); side.pack(side="left",fill="y"); side.pack_propagate(False)
        self.label(side,"LUSTRE",21,ACCENT).pack(anchor="w",padx=22,pady=(26,3))
        self.label(side,"DESKTOP COMPANION",8,MUTED).pack(anchor="w",padx=22,pady=(0,30))
        for name in ("General","Appearance","Shortcuts","About"):
            tk.Label(side,text=name,bg=TILE if name=="General" else PANEL,fg=TEXT if name=="General" else MUTED,
                     anchor="w",padx=18,pady=12,font=(self.ui_font,10)).pack(fill="x",padx=10,pady=2)
        body=tk.Frame(shell,bg=BG); body.pack(side="left",fill="both",expand=True,padx=(28,0))
        self.label(body,"Settings",24).pack(anchor="w",pady=(8,3))
        self.label(body,"A quieter, faster way to work with images.",10,MUTED).pack(anchor="w",pady=(0,25))
        self.label(body,"QUICK ACTION WHEEL",9,ACCENT).pack(anchor="w")
        self.label(body,"Invoke Lustre only when you need it.",9,MUTED).pack(anchor="w",pady=(3,10))
        tile=tk.Frame(body,bg=PANEL,padx=16,pady=16); tile.pack(fill="x",pady=(0,22))
        self.wheel=tk.BooleanVar(value=bool(self.cfg.get("wheel_enabled",True)))
        tk.Checkbutton(tile,text="Enable Ctrl + Shift + mouse-wheel gesture",variable=self.wheel,
            bg=PANEL,fg=TEXT,selectcolor=TILE,activebackground=PANEL,font=("Segoe UI Semibold",10)).pack(anchor="w")
        self.label(tile,"Select images in Explorer, hold Ctrl + Shift and scroll to choose an action. No copy step needed.",9,MUTED).pack(anchor="w",pady=(8,0))
        self.label(body,"OUTPUT LOCATION",9,ACCENT).pack(anchor="w")
        self.label(body,"Save beside each original, or use one custom destination.",9,MUTED).pack(anchor="w",pady=(3,10))
        tile2=tk.Frame(body,bg=PANEL,padx=14,pady=14); tile2.pack(fill="x",pady=(0,22))
        self.output_mode=tk.StringVar(value=str(self.cfg.get("output_mode","source")))
        tk.Radiobutton(tile2,text="Same folder as each selected image",variable=self.output_mode,value="source",
            bg=PANEL,fg=TEXT,selectcolor=TILE,activebackground=PANEL,font=(self.ui_font,10)).pack(anchor="w")
        tk.Radiobutton(tile2,text="Custom output folder",variable=self.output_mode,value="custom",
            bg=PANEL,fg=TEXT,selectcolor=TILE,activebackground=PANEL,font=(self.ui_font,10)).pack(anchor="w",pady=(5,8))
        self.output=tk.StringVar(value=str(self.cfg.get("output_dir","")))
        tk.Entry(tile2,textvariable=self.output,bg=TILE,fg=TEXT,insertbackground=TEXT,relief="flat",
                 font=(self.ui_font,10)).pack(side="left",fill="x",expand=True,ipady=10,padx=(0,10))
        self.button(tile2,"Browse",self.browse).pack(side="right")
        self.label(body,"GESTURE",9,ACCENT).pack(anchor="w")
        tile3=tk.Frame(body,bg=PANEL,padx=16,pady=16); tile3.pack(fill="x",pady=(10,0))
        self.label(tile3,"CTRL  +  SHIFT  +  SCROLL",13,ACCENT).pack(anchor="w")
        self.label(tile3,"Release Ctrl and Shift to execute the highlighted action.",9,MUTED).pack(anchor="w",pady=(5,0))
        foot=tk.Frame(body,bg=BG); foot.pack(side="bottom",fill="x")
        self.button(foot,"Save settings",self.save,True).pack(side="right")
        self.button(foot,"Close",self.destroy).pack(side="right",padx=10)
    def browse(self):
        p=filedialog.askdirectory(initialdir=self.output.get() or str(Path.home()))
        if p:self.output.set(p)
    def save(self):
        try:
            folder=Path(self.output.get()).expanduser(); folder.mkdir(parents=True,exist_ok=True)
            self.cfg["wheel_enabled"]=bool(self.wheel.get())
            self.cfg["output_mode"]=self.output_mode.get()
            self.cfg["output_dir"]=str(folder)
            CONFIG.parent.mkdir(parents=True,exist_ok=True)
            tmp=CONFIG.with_suffix(".tmp"); tmp.write_text(json.dumps(self.cfg,indent=2),encoding="utf-8"); tmp.replace(CONFIG)
            notify(); messagebox.showinfo("Lustre","Settings saved.",parent=self)
        except OSError as exc: messagebox.showerror("Lustre",str(exc),parent=self)
if __name__=="__main__": App().mainloop()
