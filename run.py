#!/usr/bin/env python3
"""Google 节点扫描器入口。离线演示和自检都不启动真实检测。"""
import sys


def _smoke_test():
    """Exercise the actual desktop widgets and packaged resources, never live I/O."""
    from pathlib import Path

    blocked = []

    def prevent_network(event, _args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto",
                     "socket.gethostbyname", "socket.gethostbyaddr"}:
            blocked.append(event)
            raise RuntimeError("network access in offline smoke test: " + event)

    sys.addaudithook(prevent_network)
    from google_node_scanner import __version__
    from google_node_scanner.ui import App, resource_path
    from google_node_scanner.probe import _ca_context
    import ssl

    context = _ca_context()
    if (not context.check_hostname or context.verify_mode != ssl.CERT_REQUIRED
            or not context.cert_store_stats()["x509_ca"]):
        raise RuntimeError("Packaged TLS trust store unavailable")

    app = App(offline=True)
    errors = []

    def record_error(exc_type, exc, _tb):
        errors.append(f"{exc_type.__name__}: {exc}")

    try:
        app.report_callback_exception = record_error
        # Keep the verification window invisible while still laying out the UI.
        if sys.platform == "win32":
            app.attributes("-alpha", 0.0)
        app.after(420, app.quit)
        app.mainloop()
        app.update_idletasks()
        if errors or blocked:
            raise RuntimeError("; ".join(errors + blocked))
        if not app.winfo_exists() or not app.tree.winfo_exists():
            raise RuntimeError("main window or results table is missing")
        if app.winfo_width() < 320 or app.winfo_height() < 200:
            raise RuntimeError("main window did not render")
        for name in ("filter_seg", "search_var", "btn_scan", "btn_export", "status_var"):
            if getattr(app, name, None) is None:
                raise RuntimeError("missing control: " + name)
        for name in ("icon.ico", "icon.png"):
            if not Path(resource_path("assets", name)).is_file():
                raise RuntimeError("missing asset: " + name)
        print(f"smoke ok {__version__} {app.winfo_width()}x{app.winfo_height()}", flush=True)
    finally:
        app.destroy()


def main():
    args = sys.argv[1:]
    if "--version" in args:
        from google_node_scanner import __version__
        print(__version__)
        return
    if "--help" in args or "-h" in args:
        print("Google IP Verdict\n"
              "  (no options)    Open the desktop app\n"
              "  --demo          Open an interactive offline demo\n"
              "  --smoke-test    Render the offline window, verify resources, then exit\n"
              "  --version       Print the app version\n"
              "  --cli [--limit N] [--api] [--port N]")
        return
    if "--smoke-test" in args:
        _smoke_test()
        return
    if "--demo" in args:
        from google_node_scanner.ui import run_gui
        run_gui(preview=True)
        return
    if "--cli" in args:
        from google_node_scanner.cli import cli_main
        sys.exit(cli_main(args))
    from google_node_scanner.ui import run_gui
    run_gui()


if __name__ == "__main__":
    main()
