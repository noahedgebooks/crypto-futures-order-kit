"""Native window over the same token-protected loopback server."""
import sys
import threading

from . import server


def main():
    try:
        import webview
    except ImportError:
        print("pywebview is not installed; opening the local app in your browser.")
        return server.main()

    webview.settings["ALLOW_FILE_URLS"] = False
    webview.settings["OPEN_DEVTOOLS_IN_DEBUG"] = False
    app, http, url = server.create_server()
    thread = None
    closed = threading.Event()
    try:
        window = webview.create_window(
            "Noah Edge Crypto Futures Order Kit", url=url,
            width=1200, height=820, min_size=(1024, 700), js_api=None)

        def closing():
            with app.lock:
                if app.active and not window.create_confirmation_dialog(
                        "Run in progress",
                        "A run is in progress. Close after it finishes? The run will continue until it "
                        "finishes, and may send orders. Choose No to keep the window open."):
                    return False
                # Prevent a new run between the close decision and server shutdown.
                app.closing = True
            if app.run_thread is not None:
                app.run_thread.join()
            return True

        window.events.closing += closing
        window.events.closed += closed.set

        def serve():
            server.serve(app, http)
            if not closed.is_set():
                window.destroy()  # Quit app and the idle timeout also close the native window.

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        webview.start(debug=False, http_server=False, private_mode=True,
                      **({"gui": "edgechromium"} if sys.platform == "win32" else {}))
    finally:
        closed.set()  # Do not dispatch another close into a stopped or failed GUI loop.
        with app.lock:
            app.closing = True
        if app.run_thread is not None:
            app.run_thread.join()
        if thread is not None:
            if thread.is_alive():
                http.shutdown()
            thread.join()
        else:
            http.server_close()
