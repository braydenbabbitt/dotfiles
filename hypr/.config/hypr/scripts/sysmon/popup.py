import json
import os
import subprocess
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402
from gi.repository import Gtk4LayerShell as LayerShell  # noqa: E402

import app  # noqa: E402
import bar  # noqa: E402
import collect  # noqa: E402

WEB_APP = "http://127.0.0.1:3100"
BAR_HEIGHT = 32
TABS = [("system", "System"), ("network", "Network"), ("hermes", "Hermes"), ("gpu", "GPU")]
HOLDER_COLOURS = ["#7FFF00", "#00BFFF", "#FFA500", "#FF69B4", "#BF00FF", "#FFD700"]
UNMANAGED_COLOUR = "#808080"


def gib(n):
    return f"{n / 1073741824:.1f}"


def rate(bps):
    for unit, size in (("GB/s", 1e9), ("MB/s", 1e6), ("KB/s", 1e3)):
        if bps >= size:
            return f"{bps / size:.1f} {unit}"
    return f"{bps:.0f} B/s"


def esc(text):
    return GLib.markup_escape_text(str(text))


def hex_rgb(colour):
    return tuple(int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))


def label(text="", css=None, markup=False, wrap=False):
    w = Gtk.Label(xalign=0)
    w.set_wrap(wrap)
    if markup:
        w.set_markup(text)
    else:
        w.set_text(text)
    if css:
        w.add_css_class(css)
    return w


def clear(box):
    while (child := box.get_first_child()) is not None:
        box.remove(child)


class Sparkline(Gtk.DrawingArea):
    """A line chart of the last values; ceiling None scales to the series' own max."""

    def __init__(self, colour, ceiling: float | None = 100.0, height=36):
        super().__init__()
        self.colour = hex_rgb(colour)
        self.ceiling = ceiling
        self.values = []
        self.set_content_height(height)
        self.set_hexpand(True)
        self.set_draw_func(self.draw)

    def update(self, values):
        self.values = values
        self.queue_draw()

    def draw(self, _area, cr, width, height):
        cr.set_source_rgba(1, 1, 1, 0.06)
        cr.rectangle(0, 0, width, height)
        cr.fill()
        if len(self.values) < 2:
            return
        top = self.ceiling or max(max(self.values), 1.0)
        step = width / (app.HISTORY_SECONDS - 1)
        x0 = width - step * (len(self.values) - 1)
        points = [(x0 + i * step, height - min(v / top, 1.0) * (height - 2) - 1) for i, v in enumerate(self.values)]
        r, g, b = self.colour
        cr.move_to(points[0][0], height)
        for x, y in points:
            cr.line_to(x, y)
        cr.line_to(points[-1][0], height)
        cr.close_path()
        cr.set_source_rgba(r, g, b, 0.25)
        cr.fill()
        cr.move_to(*points[0])
        for x, y in points[1:]:
            cr.line_to(x, y)
        cr.set_source_rgba(r, g, b, 1)
        cr.set_line_width(1.5)
        cr.stroke()


class SplitBar(Gtk.DrawingArea):
    """A horizontal bar split into (fraction, colour) segments over a dim track."""

    def __init__(self, height=14):
        super().__init__()
        self.segments = []
        self.set_content_height(height)
        self.set_hexpand(True)
        self.set_draw_func(self.draw)

    def update(self, segments):
        self.segments = segments
        self.queue_draw()

    def draw(self, _area, cr, width, height):
        cr.set_source_rgba(1, 1, 1, 0.08)
        cr.rectangle(0, 0, width, height)
        cr.fill()
        x = 0.0
        for fraction, colour in self.segments:
            w = max(fraction, 0.0) * width
            cr.set_source_rgb(*hex_rgb(colour))
            cr.rectangle(x, 0, w, height)
            cr.fill()
            x += w


def section(title):
    return label(title, css="section")


def button(text, callback):
    b = Gtk.Button(label=text)
    b.connect("clicked", lambda _b: callback())
    return b


class Popup:
    def __init__(self, application):
        self.sample = None
        self.rendered = {}
        self.window = Gtk.ApplicationWindow(application=application)
        self.window.add_css_class("sysmon-backdrop")
        self.window.set_decorated(False)
        LayerShell.init_for_window(self.window)
        LayerShell.set_namespace(self.window, "sysmon")
        LayerShell.set_layer(self.window, LayerShell.Layer.OVERLAY)
        LayerShell.set_keyboard_mode(self.window, LayerShell.KeyboardMode.EXCLUSIVE)
        LayerShell.set_exclusive_zone(self.window, -1)
        for edge in (LayerShell.Edge.TOP, LayerShell.Edge.BOTTOM, LayerShell.Edge.LEFT, LayerShell.Edge.RIGHT):
            LayerShell.set_anchor(self.window, edge, True)

        backdrop = Gtk.Box()
        backdrop.set_hexpand(True)
        backdrop.set_vexpand(True)
        self.window.set_child(backdrop)
        click = Gtk.GestureClick()
        click.connect("pressed", self.on_backdrop_click)
        backdrop.add_controller(click)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.on_key)
        self.window.add_controller(keys)

        self.panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.panel.add_css_class("panel")
        self.panel.set_halign(Gtk.Align.END)
        self.panel.set_valign(Gtk.Align.START)
        self.panel.set_margin_top(BAR_HEIGHT + 4)
        self.panel.set_margin_end(8)
        self.panel.set_size_request(460, -1)
        self.panel.set_hexpand(True)
        backdrop.append(self.panel)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_vhomogeneous(False)
        self.stack.connect("notify::visible-child-name", lambda *_: app.save_tab(self.stack.get_visible_child_name()))
        switcher = Gtk.StackSwitcher(stack=self.stack)
        self.panel.append(switcher)
        self.panel.append(self.stack)

        self.build_system()
        self.build_network()
        self.build_hermes()
        self.build_gpu()
        if (tab := app.load_tab()) in dict(TABS):
            self.stack.set_visible_child_name(tab)

    def page(self, name, title):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.add_css_class("page")
        self.stack.add_titled(box, name, title)
        return box

    def build_system(self):
        p = self.page("system", "System")
        p.append(section("CPU"))
        self.cpu_label = label()
        p.append(self.cpu_label)
        self.cpu_spark = Sparkline("#FF9F0A")
        p.append(self.cpu_spark)
        self.cores = Gtk.Grid(column_spacing=8, row_spacing=3)
        p.append(self.cores)
        self.core_bars = []
        p.append(section("Memory"))
        self.mem_label = label()
        p.append(self.mem_label)
        self.mem_spark = Sparkline("#8A2BE2")
        p.append(self.mem_spark)
        self.swap_label = label(css="dim")
        p.append(self.swap_label)

    def build_network(self):
        p = self.page("network", "Network")
        self.net_label = label(markup=True)
        p.append(self.net_label)
        p.append(section("Download"))
        self.rx_label = label()
        p.append(self.rx_label)
        self.rx_spark = Sparkline("#00BFFF", ceiling=None)
        p.append(self.rx_spark)
        p.append(section("Upload"))
        self.tx_label = label()
        p.append(self.tx_label)
        self.tx_spark = Sparkline("#FF1493", ceiling=None)
        p.append(self.tx_spark)
        self.link_label = label(css="dim")
        p.append(self.link_label)

    def build_hermes(self):
        p = self.page("hermes", "Hermes")
        self.hermes_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        p.append(self.hermes_body)
        actions = Gtk.Box(spacing=6)
        actions.append(button("Open web app", lambda: self.open_url(WEB_APP)))
        p.append(actions)
        self.hermes_result = label(css="dim", wrap=True)
        p.append(self.hermes_result)

    def build_gpu(self):
        p = self.page("gpu", "GPU")
        self.gpu_state = label(markup=True)
        p.append(self.gpu_state)
        self.vram_bar = SplitBar()
        p.append(self.vram_bar)
        self.vram_label = label(css="dim")
        p.append(self.vram_label)
        self.vram_spark = Sparkline("#7FFF00")
        p.append(self.vram_spark)
        self.gpu_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        p.append(self.gpu_body)
        actions = Gtk.Box(spacing=6)
        actions.append(button("Free", self.free_gpu))
        actions.append(button("Open GPU page", lambda: self.open_url(WEB_APP + "/gpu")))
        p.append(actions)
        self.gpu_result = label(css="dim", wrap=True)
        p.append(self.gpu_result)

    def toggle(self, monitor_name):
        if self.window.get_visible():
            self.close()
            return
        monitor = self.find_monitor(monitor_name)
        if monitor is not None:
            LayerShell.set_monitor(self.window, monitor)
        self.hermes_result.set_text("")
        self.gpu_result.set_text("")
        self.rendered.clear()
        if self.sample:
            self.render(self.sample)
        self.window.present()
        app.set_open_flag(True)

    def close(self):
        self.window.set_visible(False)
        app.set_open_flag(False)

    def find_monitor(self, name):
        monitors = Gdk.Display.get_default().get_monitors()
        for i in range(monitors.get_n_items()):
            m = monitors.get_item(i)
            if m.get_connector() == name:
                return m
        return None

    def on_backdrop_click(self, gesture, _n, x, y):
        picked = self.window.pick(x, y, Gtk.PickFlags.DEFAULT)
        if picked is None or not (picked == self.panel or picked.is_ancestor(self.panel)):
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self.close()

    def on_key(self, _ctl, keyval, _code, _state):
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        name = Gdk.keyval_name(keyval) or ""
        if name in ("1", "2", "3", "4"):
            self.stack.set_visible_child_name(TABS[int(name) - 1][0])
            return True
        return False

    def update(self, sample):
        self.sample = sample
        if self.window.get_visible():
            self.render(sample)

    def changed(self, key, value):
        encoded = json.dumps(value, sort_keys=True, default=str)
        if self.rendered.get(key) == encoded:
            return False
        self.rendered[key] = encoded
        return True

    def render(self, s):
        self.render_system(s)
        self.render_network(s)
        if self.changed("hermes", s["hermes"]):
            self.render_hermes(s["hermes"])
        self.render_gpu(s["gpu"], s["history"]["vram"])

    def render_system(self, s):
        cpu = s["cpu"]
        temp = f"  ·  {s['temp']:.0f}°C" if s["temp"] is not None else ""
        self.cpu_label.set_text(f"{cpu[0]:.0f}% of {len(cpu) - 1} cores{temp}")
        self.cpu_spark.update(s["history"]["cpu"])
        cores = cpu[1:]
        if len(self.core_bars) != len(cores):
            clear(self.cores)
            self.core_bars = []
            for i in range(len(cores)):
                level = Gtk.LevelBar(min_value=0, max_value=100)
                level.set_hexpand(True)
                self.cores.attach(label(f"{i}", css="dim"), (i % 2) * 2, i // 2, 1, 1)
                self.cores.attach(level, (i % 2) * 2 + 1, i // 2, 1, 1)
                self.core_bars.append(level)
        for level, value in zip(self.core_bars, cores):
            level.set_value(value)
        mem = s["mem"]
        self.mem_label.set_text(
            f"{gib(mem['mem_used'])} of {gib(mem['mem_total'])} GiB ({mem['mem_used'] / mem['mem_total'] * 100:.0f}%)")
        self.mem_spark.update(s["history"]["mem"])
        if mem["swap_total"]:
            self.swap_label.set_text(f"Swap {gib(mem['swap_used'])} of {gib(mem['swap_total'])} GiB")
        else:
            self.swap_label.set_text("No swap")

    def render_network(self, s):
        net = s["net"]
        if not net["iface"]:
            self.net_label.set_markup("<b>No default route</b>")
        else:
            self.net_label.set_markup(f"<b>{esc(net['iface'])}</b>")
        self.rx_label.set_text(f"↓ {rate(net['rx'])}  ·  peak {rate(max(s['history']['rx'], default=0))}")
        self.tx_label.set_text(f"↑ {rate(net['tx'])}  ·  peak {rate(max(s['history']['tx'], default=0))}")
        self.rx_spark.update(s["history"]["rx"])
        self.tx_spark.update(s["history"]["tx"])
        link = net["link"]
        if link is None:
            self.link_label.set_text("Link rate unknown")
        elif link["kind"] == "wifi":
            self.link_label.set_text(f"Wi-Fi link: {link['rx']:.0f} Mbit/s down, {link['tx']:.0f} Mbit/s up")
        else:
            self.link_label.set_text(f"Wired link: {link['rx']:.0f} Mbit/s")

    def render_hermes(self, h):
        box = self.hermes_body
        clear(box)
        if h is None:
            box.append(label(f"<span color='{bar.RED}'>hermes-panel web server isn't answering</span>", markup=True))
            box.append(label("Start it: systemctl --user start hermes-panel-web", css="dim"))
            return
        down = [s["name"] for s in h["services"] if not s["active"]]
        if down:
            box.append(label(f"<span color='{bar.RED}'>Down:</span> {esc(', '.join(down))}", markup=True, wrap=True))
        else:
            box.append(label(f"All {len(h['services'])} services up"))
        problems = [a["text"] for a in h["attention"] if a["level"] == "bad"]
        todos = [a["text"] for a in h["attention"] if a["level"] != "bad"]
        if problems:
            box.append(section("Problems"))
            for text in problems:
                box.append(label(f"<span color='{bar.RED}'>⚠</span> {esc(text)}", markup=True, wrap=True))
        if todos:
            box.append(section("To-do"))
            for text in todos:
                box.append(label(f"• {text}", wrap=True, css="dim"))
        running = [j for j in h["jobs"] if j["state"] == "running"]
        queued = [j for j in h["jobs"] if j["state"] == "queued"]
        if running or queued:
            box.append(section("Jobs"))
            for j in running:
                box.append(label(f"⠋ {j['title']}", wrap=True))
            for j in queued:
                box.append(label(f"· {j['title']}", wrap=True, css="dim"))
        failed = max((j for j in h["jobs"] if j["state"] == "failed"), key=lambda j: j["id"], default=None)
        if failed:
            box.append(section("Last failed"))
            row = Gtk.Box(spacing=6)
            text = label(f"✗ {failed['title']}", wrap=True)
            text.set_hexpand(True)
            row.append(text)
            if failed.get("retryable"):
                row.append(button("Retry", lambda: self.retry_job(failed)))
            box.append(row)

    def render_gpu(self, g, vram_history):
        self.vram_spark.update(vram_history)
        state, colour = bar.gpu_state(g)
        if g is None:
            self.gpu_state.set_markup(f"<span color='{bar.DIM}'>●</span> gpu-arbiter isn't answering")
            self.vram_bar.update([])
            self.vram_label.set_text("Start it: systemctl --user start gpu-arbiter")
            if self.changed("gpu", None):
                clear(self.gpu_body)
            return
        words = {"idle": "Idle: no leases", "chat": "A chat model is loaded",
                 "background": "Background work only", "reserved": "Reserved"}
        text = words[state]
        if state == "reserved":
            text += " by " + ", ".join(lock["owner"] for lock in g["locks"])
        self.gpu_state.set_markup(f"<span color='{colour}'>●</span> {esc(text)}")

        vram = g["vram"]
        total = vram["total_bytes"] or 1
        segments = []
        for i, lease in enumerate(g["leases"]):
            size = lease.get("measured_bytes") or lease.get("estimate_bytes") or 0
            segments.append((size / total, HOLDER_COLOURS[i % len(HOLDER_COLOURS)]))
        segments.append((vram["unmanaged_bytes"] / total, UNMANAGED_COLOUR))
        self.vram_bar.update(segments)
        self.vram_label.set_text(
            f"{gib(vram['used_bytes'])} of {gib(vram['total_bytes'])} GiB used · {gib(vram['free_bytes'])} free")

        details = {k: g.get(k) for k in ("locks", "backends", "gamemode")}
        details["leases"] = [{k: v for k, v in lease.items() if k not in ("idle_ms", "last_active")}
                             for lease in g["leases"]]
        if not self.changed("gpu", details):
            return
        box = self.gpu_body
        clear(box)
        box.append(section("Leases"))
        for i, lease in enumerate(g["leases"]):
            measured = lease.get("measured_bytes")
            size = gib(measured or lease.get("estimate_bytes") or 0)
            box.append(label(
                f"<span color='{HOLDER_COLOURS[i % len(HOLDER_COLOURS)]}'>■</span> {esc(lease['holder'])}  "
                f"<span color='#aaaaaa'>{lease['tier']} · {'' if measured else '≈'}{size} GiB · "
                f"{'busy' if lease.get('busy') else 'idle'}</span>", markup=True))
        box.append(label(f"<span color='{UNMANAGED_COLOUR}'>■</span> unmanaged  "
                         f"<span color='#aaaaaa'>{gib(vram['unmanaged_bytes'])} GiB</span>", markup=True))
        for backend in g["backends"]:
            if not backend.get("reachable"):
                box.append(label(f"<span color='{bar.RED}'>{esc(backend['name'])} unreachable</span> "
                                 f"{esc(backend.get('error', ''))}", markup=True, wrap=True))
        box.append(label(f"Gamemode {g['gamemode']}", css="dim"))

    def open_url(self, url):
        subprocess.Popen(["xdg-open", url], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.close()

    def in_background(self, work, result_label):
        result_label.set_text("…")

        def run():
            try:
                text = work()
            except Exception as e:  # noqa: BLE001
                text = f"✗ {e}"
            GLib.idle_add(result_label.set_text, text)

        threading.Thread(target=run, daemon=True).start()

    def free_gpu(self):
        def work():
            out = subprocess.run([collect.ARBITER, "free"], capture_output=True, text=True, timeout=30)
            text = (out.stdout + out.stderr).strip()
            if out.returncode != 0:
                return f"✗ {text or 'gpu-arbiter free failed'}"
            return f"✓ {text}" if text else "✓ Nothing to free"
        self.in_background(work, self.gpu_result)

    def retry_job(self, job):
        def work():
            collect.hermes_request("POST", f"/api/jobs/{job['id']}/retry")
            return f"✓ Retrying {job['title']}"
        self.in_background(work, self.hermes_result)


def load_css():
    provider = Gtk.CssProvider()
    provider.load_from_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "style.css"))
    Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


def run():
    os.makedirs(app.RUNTIME_DIR, exist_ok=True)
    if app.already_running():
        return
    app.set_open_flag(False)
    application = Gtk.Application(application_id="dotfiles.sysmon", flags=Gio.ApplicationFlags.NON_UNIQUE)
    state = {}

    def on_activate(application):
        if "popup" in state:
            return
        application.hold()
        load_css()
        popup = Popup(application)
        state["popup"] = popup

        def on_command(command, arg):
            if command == "toggle":
                GLib.idle_add(popup.toggle, arg)

        app.ControlServer(on_command).start()
        app.Sampler(lambda sample: GLib.idle_add(popup.update, sample)).start()

    application.connect("activate", on_activate)
    application.run([])
