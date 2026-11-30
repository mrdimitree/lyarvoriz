"""Точка входу застосунку: локальний сервер + власне вікно (або браузер, якщо вікно недоступне)."""
import os
import socket
import sys
import threading
import time
import webbrowser

import config
from version import VERSION

if sys.stdout is None:  # .exe без консолі: пишемо в лог, інакше print() і логер падають
    sys.stdout = sys.stderr = open(os.path.join(config.DATA_DIR, "app.log"), "a", encoding="utf-8", buffering=1)


def single_instance():
    """Два екземпляри ділили б одну сесію Telegram, тому другий не запускається."""
    lock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        lock.bind(("127.0.0.1", int(os.environ.get("CLEANER_LOCK_PORT") or 8719)))
    except OSError:
        return None
    return lock


def wait_for_instance():
    """Після оновлення стара копія ще закривається: чекаємо, поки звільнить замок."""
    attempts = 60 if "--after-update" in sys.argv else 1
    for i in range(attempts):
        lock = single_instance()
        if lock:
            return lock
        if i + 1 < attempts:
            time.sleep(0.5)
    return None


def free_port(preferred):
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", preferred))
            return preferred
        except OSError:
            pass
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main():
    lock = wait_for_instance()
    if lock is None:
        print("Застосунок уже запущений")
        return
    from werkzeug.serving import make_server

    import app as panel
    import updater

    if config.FROZEN:
        updater.cleanup()

    port = free_port(int(os.environ.get("CLEANER_PORT") or 8020))
    server = make_server("127.0.0.1", port, panel.app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    panel.auto.start()
    url = f"http://127.0.0.1:{port}/"
    print("Панель:", url, "версія", VERSION)
    if "--no-window" in sys.argv:
        thread.join()
        return
    try:
        import webview
        webview.settings["ALLOW_DOWNLOADS"] = True  # експорт правил
        webview.create_window(f"Лярворіз {VERSION}", url, width=1250, height=900)
        webview.start()  # повертається, коли вікно закрили
    except Exception as e:
        print("Вікно недоступне, відкриваю браузер:", e)
        webbrowser.open(url)
        thread.join()


if __name__ == "__main__":
    main()
