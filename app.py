import argparse
import asyncio
import json
import logging
import ssl
import threading
import tkinter as tk
from tkinter import messagebox
from tkinter import scrolledtext
import os
import webbrowser
from typing import Dict, Iterable, Optional, Tuple

import pystray
from PIL import Image, ImageDraw
from aiohttp import ClientResponse, ClientSession, ClientTimeout, web


HOP_BY_HOP_HEADERS = {
    "connection", "keep-alive", "proxy-authenticate", 
    "proxy-authorization", "te", "trailer", "transfer-encoding", "upgrade",
}

def load_config(path: str) -> Dict[str, object]:
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)

def sanitize_headers(headers: Iterable[Tuple[str, str]]) -> Dict[str, str]:
    cleaned: Dict[str, str] = {}
    for key, value in headers:
        if key.lower() in HOP_BY_HOP_HEADERS:
            continue
        if key.lower() in ("host", "authorization", "x-api-key", "anthropic-version"):
            continue
        cleaned[key] = value
    return cleaned

def add_forwarded_headers(headers: Dict[str, str], request: web.Request) -> None:
    peer = request.transport.get_extra_info("peername") if request.transport else None
    if peer:
        ip = peer[0]
        existing = headers.get("x-forwarded-for")
        headers["x-forwarded-for"] = f"{existing}, {ip}" if existing else ip
    headers.setdefault("x-forwarded-proto", request.scheme)
    headers.setdefault("x-forwarded-host", request.host)

def apply_auth_headers(headers: Dict[str, str], cfg: Dict[str, object]) -> None:
    api_key = str(cfg.get("api_key", "")).strip()
    if api_key:
        headers["x-api-key"] = api_key
        headers["Authorization"] = f"Bearer {api_key}"
    version = str(cfg.get("anthropic_version", "")).strip()
    if version:
        headers["anthropic-version"] = version

def build_timeout(cfg: Dict[str, object]) -> ClientTimeout:
    try:
        connect_value = float(cfg.get("connect_timeout_seconds", 30))
    except (TypeError, ValueError):
        connect_value = 30.0
    try:
        read_value = float(cfg.get("read_timeout_seconds", 0))
    except (TypeError, ValueError):
        read_value = 0.0
    sock_read = None if read_value <= 0 else read_value
    return ClientTimeout(total=None, sock_connect=connect_value, sock_read=sock_read)

def build_ssl_context(cfg: Dict[str, object]) -> Optional[ssl.SSLContext]:
    if not cfg.get("tls_enabled", False):
        return None
    cert_file = str(cfg.get("tls_cert_file", "")).strip()
    key_file = str(cfg.get("tls_key_file", "")).strip()
    if not cert_file or not key_file:
        raise ValueError("TLS enabled but tls_cert_file/tls_key_file not set")
    if not os.path.exists(cert_file) or not os.path.exists(key_file):
        raise FileNotFoundError(f"Cert/Key file not found: {cert_file} / {key_file}")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certfile=cert_file, keyfile=key_file)
    return context

async def stream_response(request: web.Request, upstream: ClientResponse) -> web.StreamResponse:
    resp_headers = sanitize_headers(upstream.headers.items())
    downstream = web.StreamResponse(status=upstream.status, headers=resp_headers)
    await downstream.prepare(request)
    try:
        async for chunk in upstream.content.iter_chunked(8192):
            await downstream.write(chunk)
        await downstream.write_eof()
    except (asyncio.CancelledError, ConnectionResetError):
        pass
    return downstream

async def handle(request: web.Request) -> web.StreamResponse:
    if request.path == "/health":
        return web.json_response({"status": "ok"})

    cfg: Dict[str, object] = request.app["config"]
    session: ClientSession = request.app["session"]
    base_url = str(cfg.get("upstream_base_url", "https://api.anthropic.com")).rstrip("/")
    upstream_url = f"{base_url}{request.rel_url}"

    headers = sanitize_headers(request.headers.items())
    apply_auth_headers(headers, cfg)
    add_forwarded_headers(headers, request)

    logging.info(f"-> {request.method} {request.rel_url}")

    data: Optional[bytes] = None
    if request.can_read_body:
        body = await request.read()
        content_type = request.headers.get("content-type", "")
        if "application/json" in content_type and body:
            try:
                payload = json.loads(body)
                model = payload.get("model")
                if isinstance(model, str):
                    if model == "claude-opus-4-7" or model.startswith("claude-opus"):
                        payload["model"] = str(cfg.get("default_model", "mimo-v2.5-pro"))
                    elif model == "claude-sonnet-4-7" or model.startswith("claude-sonnet"):
                        payload["model"] = str(cfg.get("default_model", "mimo-v2.5-pro"))
                    elif model == "claude-haiku-4-7" or model.startswith("claude-haiku"):
                        payload["model"] = str(cfg.get("default_model", "mimo-v2.5-pro"))
                body = json.dumps(payload).encode("utf-8")
                headers["content-length"] = str(len(body))
            except json.JSONDecodeError:
                pass
        data = body

    try:
        async with session.request(
            request.method,
            upstream_url,
            headers=headers,
            data=data,
            allow_redirects=False,
        ) as upstream:
            logging.info(f"<- {upstream.status} {request.rel_url}")
            return await stream_response(request, upstream)
    except Exception as exc:
        logging.exception("upstream request failed")
        return web.json_response({"error": "bad_gateway", "message": str(exc)}, status=502)

def create_app(cfg: Dict[str, object]) -> web.Application:
    app = web.Application()
    app["config"] = cfg
    app.router.add_route("*", "/{tail:.*}", handle)
    async def on_startup(app: web.Application) -> None:
        timeout = build_timeout(app["config"])
        app["session"] = ClientSession(timeout=timeout, auto_decompress=False)
    async def on_cleanup(app: web.Application) -> None:
        session = app.get("session")
        if session:
            await session.close()
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


# ==========================================
# GUI & Server Threading
# ==========================================

class ForwarderServer:
    def __init__(self, config_file="config.json"):
        self.config_file = config_file
        self.cfg = {}
        self.host = "127.0.0.1"
        self.port = 8088
        self.ssl_context = None
        
        self.loop = None
        self.runner = None
        self.thread = None
        self.is_running = False

    def load_config(self):
        self.cfg = load_config(self.config_file)
        self.host = str(self.cfg.get("listen_host", "127.0.0.1"))
        self.port = int(self.cfg.get("listen_port", 8088))
        self.ssl_context = build_ssl_context(self.cfg)

    def start(self):
        if self.is_running:
            return
        self.load_config() # Reload config on every start
        self.is_running = True
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        asyncio.set_event_loop(self.loop)
        app = create_app(self.cfg)
        self.runner = web.AppRunner(app)
        self.loop.run_until_complete(self.runner.setup())
        site = web.TCPSite(self.runner, self.host, self.port, ssl_context=self.ssl_context)
        self.loop.run_until_complete(site.start())
        self.loop.run_forever()

    def stop(self):
        if not self.is_running:
            return
        self.is_running = False
        if self.loop and self.runner:
            # Schedule the cleanup block
            future = asyncio.run_coroutine_threadsafe(self._cleanup(), self.loop)
            try:
                future.result(timeout=5)
            except Exception:
                pass
            self.loop.call_soon_threadsafe(self.loop.stop)
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=5)

    async def _cleanup(self):
        await self.runner.cleanup()

def create_tray_icon():
    image = Image.new('RGBA', (64, 64), color=(0, 0, 0, 0))
    dc = ImageDraw.Draw(image)
    dc.rectangle([(8, 8), (56, 56)], fill=(220, 53, 69), outline=(255, 255, 255), width=3)
    dc.ellipse([(20, 20), (44, 44)], fill=(255, 255, 255))
    return image


class TextHandler(logging.Handler):
    def __init__(self, text_widget):
        super().__init__()
        self.text_widget = text_widget

    def emit(self, record):
        msg = self.format(record)
        def append():
            self.text_widget.configure(state='normal')
            self.text_widget.insert(tk.END, msg + '\n')
            self.text_widget.see(tk.END)
            self.text_widget.configure(state='disabled')
        try:
            self.text_widget.after(0, append)
        except Exception:
            pass


class AppGUI:
    def __init__(self, root, server):
        self.root = root
        self.server = server
        self.root.title("Mimo Forwarder v1.0")
        self.root.geometry("520x450")
        self.root.resizable(False, False)
        # 拦截右上角关闭按钮，使其最小化到托盘
        self.root.protocol('WM_DELETE_WINDOW', self.hide_window)

        self.tray_icon = None

        # --- UI 元素 ---
        self.status_var = tk.StringVar()
        self.status_var.set("状态: 未启动")
        tk.Label(root, textvariable=self.status_var, pady=10, font=("Arial", 10)).pack()

        frame = tk.Frame(root)
        frame.pack(pady=5)

        self.btn_start = tk.Button(frame, text="启动服务", command=self.on_start, width=10, relief=tk.GROOVE)
        self.btn_start.pack(side=tk.LEFT, padx=5)

        self.btn_stop = tk.Button(frame, text="停止服务", command=self.on_stop, width=10, relief=tk.GROOVE, state=tk.DISABLED)
        self.btn_stop.pack(side=tk.LEFT, padx=5)

        self.btn_settings = tk.Button(frame, text="设置", command=self.on_settings, width=8, relief=tk.GROOVE)
        self.btn_settings.pack(side=tk.LEFT, padx=5)

        self.btn_about = tk.Button(frame, text="退出进程", command=self.on_exit, width=8, relief=tk.GROOVE)
        self.btn_about.pack(side=tk.LEFT, padx=5)

        # 日志区域
        log_frame = tk.Frame(root)
        log_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)
        
        tk.Label(log_frame, text="运行日志:", fg="grey", font=("Arial", 9)).pack(anchor=tk.W)
        self.log_text = scrolledtext.ScrolledText(log_frame, state='disabled', height=12, font=("Consolas", 9), bg="#f5f5f5")
        self.log_text.pack(fill=tk.BOTH, expand=True)

        # 设置日志处理器
        text_handler = TextHandler(self.log_text)
        text_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s: %(message)s", datefmt="%H:%M:%S"))
        logging.getLogger().addHandler(text_handler)
        logging.getLogger().setLevel(logging.INFO)

        tk.Label(root, text="注: 关闭窗口会最小化到系统托盘", fg="grey", font=("Arial", 8)).pack(side=tk.BOTTOM, pady=5)

    def on_start(self):
        try:
            self.server.start()
            mode = "HTTPS" if self.server.ssl_context else "HTTP"
            self.status_var.set(f"状态: 运行中 (监听 {self.server.host}:{self.server.port} [{mode}])")
            self.btn_start.config(state=tk.DISABLED)
            self.btn_stop.config(state=tk.NORMAL)
        except Exception as e:
            messagebox.showerror("启动失败", str(e))

    def on_stop(self):
        self.server.stop()
        self.status_var.set("状态: 未启动")
        self.btn_start.config(state=tk.NORMAL)
        self.btn_stop.config(state=tk.DISABLED)

    def on_settings(self):
        if os.path.exists("config.json"):
            if os.name == 'nt':
                os.startfile("config.json")
            else:
                webbrowser.open("config.json")
        else:
            messagebox.showwarning("提示", "未找到 config.json，请先手动创建")

    def on_exit(self, icon=None, item=None):
        self.server.stop()
        if self.tray_icon:
            self.tray_icon.stop()
        self.root.destroy()
        os._exit(0)

    def show_window(self, icon, item):
        if self.tray_icon:
            self.tray_icon.stop()
            self.tray_icon = None
        self.root.after(0, self.root.deiconify)

    def hide_window(self):
        self.root.withdraw()
        image = create_tray_icon()
        menu = pystray.Menu(
            pystray.MenuItem('显示面板', self.show_window, default=True),
            pystray.MenuItem('完全退出', self.on_exit)
        )
        self.tray_icon = pystray.Icon("MimoForwarder", image, "Mimo Forwarder", menu)
        threading.Thread(target=self.tray_icon.run, daemon=True).start()


def main():
    # 移除 basicConfig 直接到控制台的输出，防止无控制台模式下报错
    server = ForwarderServer(config_file="config.json")
    root = tk.Tk()
    app = AppGUI(root, server)
    root.mainloop()

if __name__ == "__main__":
    main()
