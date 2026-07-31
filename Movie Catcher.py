import asyncio
import threading
import queue
import tkinter as tk
from tkinter import ttk, scrolledtext
from datetime import datetime
import aiohttp
from playwright.async_api import async_playwright
import urllib.parse
import json
import os

SETTINGS_FILE = "monitor_settings.json"

DEFAULT_SETTINGS = {
    "url": "https://example.com",
    "keyword": "keyword",
    "use_discord": True,
    "discord_webhook": "https://discord.com/api/webhooks/...",
    "use_whatsapp": False,
    "whatsapp_api_key": "",
    "whatsapp_receivers": "",
    "interval": 8,
    "post_load_delay": 1,
    "headless": False,
    "case_insensitive": True,
    "custom_message": "🎬 Keyword '{keyword}' found at {url}\n🕒 {datetime}"
}

# ----------------------------------------------------------------------
async def send_whatsapp(api_key: str, receivers: list, message: str):
    for number in receivers:
        try:
            encoded_msg = urllib.parse.quote(message)
            url = f"https://api.callmebot.com/whatsapp.php?phone={number}&text={encoded_msg}&apikey={api_key}"
            async with aiohttp.ClientSession() as session:
                async with session.get(url) as resp:
                    if resp.status == 200:
                        body = await resp.text()
                        print(f"[WhatsApp] Sent to {number}: {body}")
                    else:
                        print(f"[WhatsApp] Failed for {number} (status {resp.status})")
        except Exception as e:
            print(f"[WhatsApp] Error sending to {number}: {e}")
    return True

# ----------------------------------------------------------------------
async def monitor(settings: dict, stop_event: threading.Event, log_queue: queue.Queue):
    url = settings["url"]
    keyword = settings["keyword"]
    use_discord = settings["use_discord"]
    discord_webhook = settings["discord_webhook"]
    use_whatsapp = settings["use_whatsapp"]
    whatsapp_api_key = settings["whatsapp_api_key"]
    receivers = settings["whatsapp_receivers"]
    interval = settings["interval"]
    post_load_delay = settings["post_load_delay"]
    headless = settings["headless"]
    case_insensitive = settings["case_insensitive"]
    custom_message = settings.get("custom_message", "").strip()

    log = lambda msg: log_queue.put(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}")
    edge_path = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
    async with async_playwright() as p:
        launch_args = ["--disable-http2"]
        if not headless:
            launch_args.append("--start-maximized")
        browser = await p.chromium.launch(executable_path=edge_path, headless=False,args=["--start-maximized"])
        context = await browser.new_context(no_viewport=True)
        page = await context.new_page()

        log(f"Monitor started. Looking for: '{keyword}' (case{'‑insensitive' if case_insensitive else '‑sensitive'})")

        try:
            while not stop_event.is_set():
                # 1. Load the page (with retry)
                success = False
                for attempt in range(2):
                    try:
                        resp = await page.goto(url, wait_until="domcontentloaded", timeout=60000)
                        status = resp.status if resp else "unknown"
                        log(f"Page loaded. HTTP status: {status}")
                        success = True
                        break
                    except Exception as e:
                        log(f"⚠️ Navigation attempt {attempt+1} failed: {e}")
                        if attempt == 0:
                            await asyncio.sleep(3)
                if not success:
                    log("❌ Page could not be loaded. Waiting for next cycle...")
                    await asyncio.sleep(interval)
                    continue

                # 2. Post‑load delay
                if post_load_delay > 0:
                    log(f"⏳ Waiting {post_load_delay}s for dynamic content...")
                    await asyncio.sleep(post_load_delay)

                # 3. Search using both methods
                found = False
                method_used = ""

                # -- Old way: visible text (inner_text)
                visible_text = await page.inner_text("body")
                if case_insensitive:
                    found = keyword.lower() in visible_text.lower()
                else:
                    found = keyword in visible_text
                if found:
                    method_used = "visible text"
                else:
                    # -- New way: fallback to raw HTML source
                    html_source = await page.content()
                    if case_insensitive:
                        found = keyword.lower() in html_source.lower()
                    else:
                        found = keyword in html_source
                    if found:
                        method_used = "HTML source"

                # 4. Notify if found
                if found:
                    log(f"✅ Keyword '{keyword}' found via {method_used}!")
                    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

                    if custom_message:
                        msg = custom_message.replace("{keyword}", keyword).replace("{url}", url).replace("{datetime}", now_str)
                    else:
                        msg = (f"🎬 Keyword Detected\n"
                               f"🔔 '{keyword}' found on {url}\n"
                               f"🕒 {now_str}")

                    if use_discord and discord_webhook:
                        payload = {"content": msg}
                        try:
                            async with aiohttp.ClientSession() as session:
                                async with session.post(discord_webhook, json=payload) as resp:
                                    if resp.status == 204:
                                        log("📨 Discord webhook sent.")
                                    else:
                                        log(f"⚠️ Discord failed (status {resp.status})")
                        except Exception as e:
                            log(f"❌ Discord error: {e}")

                    if use_whatsapp and whatsapp_api_key and receivers:
                        try:
                            await send_whatsapp(whatsapp_api_key, receivers, msg)
                            log("📱 WhatsApp notifications sent.")
                        except Exception as e:
                            log(f"❌ WhatsApp error: {e}")
                else:
                    log(f"❌ '{keyword}' not found in visible text or HTML source. Refreshing in {interval}s...")

                # 5. Wait for next refresh
                for _ in range(interval * 10):
                    if stop_event.is_set():
                        break
                    await asyncio.sleep(0.1)

        finally:
            await browser.close()
            log("Monitor stopped.")

# ----------------------------------------------------------------------
def load_settings():
    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE, "r") as f:
                saved = json.load(f)
            merged = DEFAULT_SETTINGS.copy()
            merged.update(saved)
            return merged
        except Exception:
            pass
    return DEFAULT_SETTINGS.copy()

def save_settings(settings: dict):
    try:
        with open(SETTINGS_FILE, "w") as f:
            json.dump(settings, f, indent=4)
    except Exception as e:
        print(f"⚠️ Could not save settings: {e}")

# ----------------------------------------------------------------------
class MonitorApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Web Keyword Monitor")
        self.root.geometry("700x750")
        self.root.resizable(True, True)

        self.stop_event = threading.Event()
        self.monitor_thread = None
        self.log_queue = queue.Queue()

        self.settings = load_settings()

        main_frame = ttk.Frame(root, padding="10")
        main_frame.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)

        # URL
        ttk.Label(main_frame, text="Target URL:").grid(row=0, column=0, sticky=tk.W, pady=2)
        self.url_var = tk.StringVar(value=self.settings["url"])
        url_entry = ttk.Entry(main_frame, textvariable=self.url_var, width=70)
        url_entry.grid(row=0, column=1, columnspan=3, sticky=(tk.W, tk.E), pady=2)

        # Keyword
        ttk.Label(main_frame, text="Keyword:").grid(row=1, column=0, sticky=tk.W, pady=2)
        self.keyword_var = tk.StringVar(value=self.settings["keyword"])
        ttk.Entry(main_frame, textvariable=self.keyword_var, width=20).grid(row=1, column=1, sticky=tk.W, pady=2)

        # Case‑insensitive
        self.case_insensitive_var = tk.BooleanVar(value=self.settings["case_insensitive"])
        ttk.Checkbutton(main_frame, text="Case‑insensitive (like Ctrl+F)", variable=self.case_insensitive_var).grid(row=1, column=2, sticky=tk.W, pady=2)

        # Discord
        self.use_discord_var = tk.BooleanVar(value=self.settings["use_discord"])
        ttk.Checkbutton(main_frame, text="Use Discord", variable=self.use_discord_var).grid(row=2, column=0, sticky=tk.W, pady=2)
        ttk.Label(main_frame, text="Webhook URL:").grid(row=2, column=1, sticky=tk.W, pady=2)
        self.discord_url_var = tk.StringVar(value=self.settings["discord_webhook"])
        ttk.Entry(main_frame, textvariable=self.discord_url_var, width=60).grid(row=2, column=2, columnspan=2, sticky=(tk.W, tk.E), pady=2)

        # WhatsApp
        self.use_whatsapp_var = tk.BooleanVar(value=self.settings["use_whatsapp"])
        ttk.Checkbutton(main_frame, text="Use WhatsApp (CallMeBot)", variable=self.use_whatsapp_var).grid(row=3, column=0, sticky=tk.W, pady=2)
        ttk.Label(main_frame, text="API Key:").grid(row=3, column=1, sticky=tk.W, pady=2)
        self.whatsapp_api_key_var = tk.StringVar(value=self.settings["whatsapp_api_key"])
        ttk.Entry(main_frame, textvariable=self.whatsapp_api_key_var, width=30).grid(row=3, column=2, sticky=tk.W, pady=2)
        ttk.Label(main_frame, text="Receivers (comma sep., no +):").grid(row=4, column=1, sticky=tk.W, pady=2)
        self.whatsapp_receivers_var = tk.StringVar(value=self.settings["whatsapp_receivers"])
        ttk.Entry(main_frame, textvariable=self.whatsapp_receivers_var, width=40).grid(row=4, column=2, columnspan=2, sticky=(tk.W, tk.E), pady=2)

        # Interval, Post‑load delay, Headless
        ttk.Label(main_frame, text="Interval (sec):").grid(row=5, column=0, sticky=tk.W, pady=2)
        self.interval_var = tk.IntVar(value=self.settings["interval"])
        ttk.Spinbox(main_frame, from_=1, to=3600, textvariable=self.interval_var, width=5).grid(row=5, column=1, sticky=tk.W, pady=2)

        ttk.Label(main_frame, text="Post‑load delay (sec):").grid(row=5, column=2, sticky=tk.W, pady=2)
        self.post_load_delay_var = tk.IntVar(value=self.settings["post_load_delay"])
        ttk.Spinbox(main_frame, from_=0, to=30, textvariable=self.post_load_delay_var, width=5).grid(row=5, column=3, sticky=tk.W, pady=2)

        self.headless_var = tk.BooleanVar(value=self.settings["headless"])
        ttk.Checkbutton(main_frame, text="Headless browser", variable=self.headless_var).grid(row=6, column=0, columnspan=2, sticky=tk.W, pady=2)

        # Custom message
        ttk.Label(main_frame, text="Notification message:").grid(row=7, column=0, sticky=tk.W, pady=2)
        ttk.Label(main_frame, text="Placeholders: {keyword}, {url}, {datetime}", foreground="gray").grid(row=7, column=1, columnspan=3, sticky=tk.W, pady=2)
        msg_frame = ttk.Frame(main_frame)
        msg_frame.grid(row=8, column=0, columnspan=4, sticky=(tk.W, tk.E), pady=2)
        self.custom_message_text = tk.Text(msg_frame, height=4, wrap=tk.WORD)
        self.custom_message_text.insert("1.0", self.settings["custom_message"])
        scrollbar = ttk.Scrollbar(msg_frame, orient=tk.VERTICAL, command=self.custom_message_text.yview)
        self.custom_message_text.configure(yscrollcommand=scrollbar.set)
        self.custom_message_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        # Buttons
        self.start_btn = ttk.Button(main_frame, text="Start Monitoring", command=self.start_monitoring)
        self.start_btn.grid(row=9, column=0, pady=10)
        self.stop_btn = ttk.Button(main_frame, text="Stop", command=self.stop_monitoring, state=tk.DISABLED)
        self.stop_btn.grid(row=9, column=1, pady=10)

        # Log
        log_frame = ttk.LabelFrame(main_frame, text="Log", padding="5")
        log_frame.grid(row=10, column=0, columnspan=4, sticky=(tk.W, tk.E, tk.N, tk.S), pady=10)
        main_frame.rowconfigure(10, weight=1)
        main_frame.columnconfigure(3, weight=1)
        self.log_text = scrolledtext.ScrolledText(log_frame, height=12, state='normal', wrap=tk.WORD)
        self.log_text.pack(fill=tk.BOTH, expand=True)

        self.poll_log_queue()

    def poll_log_queue(self):
        while not self.log_queue.empty():
            msg = self.log_queue.get_nowait()
            self.log_text.insert(tk.END, msg + "\n")
            self.log_text.see(tk.END)
        self.root.after(100, self.poll_log_queue)

    def _collect_settings(self):
        return {
            "url": self.url_var.get().strip(),
            "keyword": self.keyword_var.get().strip(),
            "case_insensitive": self.case_insensitive_var.get(),
            "use_discord": self.use_discord_var.get(),
            "discord_webhook": self.discord_url_var.get().strip(),
            "use_whatsapp": self.use_whatsapp_var.get(),
            "whatsapp_api_key": self.whatsapp_api_key_var.get().strip(),
            "whatsapp_receivers": self.whatsapp_receivers_var.get().strip(),
            "interval": self.interval_var.get(),
            "post_load_delay": self.post_load_delay_var.get(),
            "headless": self.headless_var.get(),
            "custom_message": self.custom_message_text.get("1.0", tk.END).strip()
        }

    def start_monitoring(self):
        settings = self._collect_settings()
        receivers_list = [n.strip() for n in settings["whatsapp_receivers"].split(",") if n.strip()]

        if not settings["url"]:
            self.log_queue.put("❌ URL cannot be empty.")
            return
        if not settings["keyword"]:
            self.log_queue.put("❌ Keyword cannot be empty.")
            return

        save_settings(settings)

        monitor_settings = settings.copy()
        monitor_settings["whatsapp_receivers"] = receivers_list

        self.start_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.NORMAL)

        self.stop_event.clear()
        self.log_queue.put("▶️ Starting new monitoring session...")

        self.monitor_thread = threading.Thread(
            target=asyncio.run,
            args=(monitor(monitor_settings, self.stop_event, self.log_queue),),
            daemon=True
        )
        self.monitor_thread.start()

    def stop_monitoring(self):
        self.log_queue.put("⏹️ Stop requested...")
        self.stop_event.set()
        if self.monitor_thread and self.monitor_thread.is_alive():
            self.monitor_thread.join(timeout=5)
        self.start_btn.config(state=tk.NORMAL)
        self.stop_btn.config(state=tk.DISABLED)

    def on_close(self):
        self.stop_event.set()
        if self.monitor_thread and self.monitor_thread.is_alive():
            self.monitor_thread.join(timeout=2)
        self.root.destroy()

# ----------------------------------------------------------------------
if __name__ == "__main__":
    root = tk.Tk()
    app = MonitorApp(root)
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    root.mainloop()