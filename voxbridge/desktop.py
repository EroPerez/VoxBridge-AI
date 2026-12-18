"""Desktop control panel for file translation and the Linux live route."""
import json
from pathlib import Path
import queue
import signal
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import ttk,filedialog,messagebox

ROOT=Path(__file__).resolve().parents[1]
class Desktop:
    def __init__(self,root):
        self.root=root;root.title("VoxBridge AI");root.geometry("850x640")
        self.child=None;self.events=queue.Queue(256);self.closing=False
        self.config=tk.StringVar(value=str(ROOT/"configs/local.example.json"))
        self.mine=tk.StringVar(value="es");self.theirs=tk.StringVar(value="en")
        self.out_mode=tk.StringVar(value="translate");self.in_mode=tk.StringVar(value="captions")
        self.mic=tk.StringVar();self.headphones=tk.StringVar();self.call_speaker=tk.StringVar();self.send=tk.StringVar()
        self.status=tk.StringVar(value="Ready — audio capture is off")
        self.cloud=tk.BooleanVar(value=False);self.captions=tk.BooleanVar(value=True)
        self.original=tk.BooleanVar(value=False)
        self._layout()
        root.protocol("WM_DELETE_WINDOW",self.close)
        root.after(100,self.poll)
    def _layout(self):
        outer=ttk.Frame(self.root,padding=18);outer.pack(fill="both",expand=True)
        ttk.Label(outer,text="VoxBridge AI",font=("TkDefaultFont",20,"bold")).pack(anchor="w")
        ttk.Label(outer,textvariable=self.status).pack(anchor="w",pady=(4,10))
        cfg=ttk.Frame(outer);cfg.pack(fill="x")
        ttk.Label(cfg,text="Model configuration").pack(side="left")
        ttk.Entry(cfg,textvariable=self.config).pack(side="left",fill="x",expand=True,padx=8)
        ttk.Button(cfg,text="Browse",command=self.browse).pack(side="left")
        ttk.Checkbutton(outer,text="Allow external cloud processing (only if selected in configuration)",variable=self.cloud).pack(anchor="w",pady=4)
        rows=ttk.Frame(outer);rows.pack(fill="x",pady=4)
        for col,(name,var,values) in enumerate((
            ("My language",self.mine,("es","en")),("Other speaker",self.theirs,("es","en")),
            ("Outgoing mode",self.out_mode,("translate","normalize","captions","original","mute")),
            ("Incoming mode",self.in_mode,("translate","normalize","captions","original","mute")))):
            f=ttk.Frame(rows);f.grid(row=0,column=col,sticky="ew",padx=(0,8))
            rows.columnconfigure(col,weight=1);ttk.Label(f,text=name).pack(anchor="w")
            ttk.Combobox(f,textvariable=var,values=values,state="readonly",width=14).pack(fill="x")
        audio=ttk.LabelFrame(outer,text="Live calls (Linux / Windows)",padding=8);audio.pack(fill="x",pady=8)
        fields=[("Microphone source",self.mic),("Headphones sink",self.headphones)]
        if sys.platform=="win32":fields.extend([("Call speaker ID",self.call_speaker),("Virtual send ID",self.send)])
        for label,var in fields:
            r=ttk.Frame(audio);r.pack(fill="x",pady=2);ttk.Label(r,text=label,width=19).pack(side="left")
            ttk.Entry(r,textvariable=var).pack(side="left",fill="x",expand=True)
        ttk.Checkbutton(audio,text="Permit original audio on original/captions routes",variable=self.original).pack(anchor="w")
        ttk.Checkbutton(audio,text="Show ephemeral bilingual captions in this window",variable=self.captions).pack(anchor="w")
        buttons=ttk.Frame(audio);buttons.pack(fill="x",pady=4)
        state="normal" if sys.platform.startswith("linux") or sys.platform=="win32" else "disabled"
        ttk.Button(buttons,text="List devices",command=self.devices,state=state).pack(side="left")
        ttk.Button(buttons,text="Start live",command=self.start,state=state).pack(side="left",padx=8)
        ttk.Button(buttons,text="Stop",command=self.stop).pack(side="left")
        files=ttk.Frame(outer);files.pack(fill="x",pady=4)
        ttk.Button(files,text="Translate / normalize audio file",command=self.file_process).pack(side="left")
        ttk.Button(files,text="Import transcript from Hex",command=self.hex_import).pack(side="left",padx=8)
        ttk.Button(files,text="Clear transcript",command=lambda:self.log.delete("1.0","end")).pack(side="left")
        self.log=tk.Text(outer,wrap="word",height=12);self.log.pack(fill="both",expand=True,pady=(8,0))
    def browse(self):
        p=filedialog.askopenfilename(filetypes=[("JSON","*.json")])
        if p:self.config.set(p)
    def command(self):
        p=Path(self.config.get()).expanduser()
        if not p.is_file():raise ValueError("Select an existing model configuration")
        cfg=json.loads(p.read_text(encoding="utf-8"))
        if cfg.get("profile")=="hybrid":
            if not self.cloud.get() or not messagebox.askyesno("Cloud processing","Transmit speech/text to the configured cloud service for this action?"):
                raise ValueError("Cloud processing not authorized")
        return ["--config",str(p)]+(["--allow-cloud"] if self.cloud.get() else [])
    def launch(self,args,kind):
        if self.child is not None:
            messagebox.showwarning("Busy","Stop the current action first.");return
        self.status.set(kind+" — running")
        try:
            self.child=subprocess.Popen([sys.executable,*args],cwd=ROOT,stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,text=True,encoding="utf-8",errors="replace",bufsize=1,
                start_new_session=sys.platform!="win32",
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform=="win32" else 0)
        except OSError as exc:self.status.set("Launch failed");messagebox.showerror("VoxBridge",str(exc));return
        child=self.child
        def reader():
            try:
                for line in child.stdout:
                    try:self.events.put(("line",line),timeout=1)
                    except queue.Full:
                        child.terminate();break
            finally:
                child.stdout.close()
                code=child.wait()
                self.events.put(("done",code))
        threading.Thread(target=reader,daemon=True).start()
    def devices(self):
        if sys.platform=="win32":
            # Use Python bridge's native executable via a safe fixed script/argument list.
            self.launch(["-m","voxbridge.windows_devices"],"Device list")
        else:self.launch(["adapters/linux/bridge.py","devices"],"Device list")
    def start(self):
        try:
            if not self.mic.get() or not self.headphones.get():raise ValueError("Enter the explicit device IDs")
            if not messagebox.askyesno("Start live","Capture selected audio and process it only for this session? Notify other participants and select the printed virtual devices in the call app."):
                return
            if sys.platform=="win32":
                if not self.call_speaker.get() or not self.send.get():raise ValueError("Enter both distinct Windows virtual render endpoint IDs")
                adapter=["adapters/windows/bridge.py","--call-speaker",self.call_speaker.get(),"--send",self.send.get()]
            else:adapter=["adapters/linux/bridge.py","start"]
            args=[*adapter,"--mic",self.mic.get(),"--headphones",self.headphones.get(),
                  "--my-language",self.mine.get(),"--their-language",self.theirs.get(),
                  "--out-mode",self.out_mode.get(),"--in-mode",self.in_mode.get(),"--confirm-processed-audio",*self.command()]
            if self.original.get():args.append("--confirm-original-audio")
            if self.captions.get():args.append("--show-captions")
            self.launch(args,"Live session")
        except (ValueError,OSError) as exc:messagebox.showerror("VoxBridge",str(exc))
    def file_process(self):
        src=filedialog.askopenfilename()
        if not src:return
        dst=filedialog.asksaveasfilename(defaultextension=".wav",filetypes=[("WAV","*.wav")])
        if not dst:return
        try:self.launch(["-m","voxbridge","process","--source",self.mine.get(),"--target",self.theirs.get(),
                        "--input",src,"--output",dst,*self.command()],"Audio file")
        except (ValueError,OSError) as exc:messagebox.showerror("VoxBridge",str(exc))
    def hex_import(self):
        src=filedialog.askopenfilename()
        if src:self.launch(["-m","voxbridge","hex-import",src],"Hex import")
    def stop(self):
        if self.child and self.child.poll() is None:
            self.status.set("Stopping…")
            try:
                if sys.platform=="win32":self.child.send_signal(signal.CTRL_BREAK_EVENT)
                else:self.child.send_signal(signal.SIGINT)
            except OSError:pass
            child=self.child
            def fallback():
                if child.poll() is None:child.terminate()
            self.root.after(5000,fallback)
    def close(self):
        if self.child:
            self.closing=True;self.stop()
        else:self.root.destroy()
    def poll(self):
        try:
            for _ in range(100):
                kind,value=self.events.get_nowait()
                if kind=="line":
                    self.log.insert("end",value);self.log.see("end")
                    if int(self.log.index("end-1c").split(".")[0])>2000:self.log.delete("1.0","500.0")
                else:
                    self.child=None;self.status.set("Ready — capture off" if value==0 else f"Stopped (exit {value}) — capture off")
        except queue.Empty:pass
        if self.closing and not self.child:self.root.destroy();return
        self.root.after(100,self.poll)

def main():
    root=tk.Tk();Desktop(root);root.mainloop()
if __name__=="__main__":main()
