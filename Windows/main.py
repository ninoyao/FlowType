"""Windows GUI entry point. The spawned recognizer never imports Qt or opens audio."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "Service")]


def main():
    import hashlib
    from PySide6.QtCore import QLockFile
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import QApplication
    import storage as store

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("FlowType")
    if "--icon" in sys.argv:
        from hud import icon
        return 0 if icon().pixmap(256, 256).save(sys.argv[-1], "ICO") else 1

    background = "--background" in sys.argv
    store.ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = "FlowType-" + hashlib.sha256(str(store.ROOT.resolve()).lower().encode()).hexdigest()[:20]
    lock = QLockFile(str(store.ROOT / "app.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        if not background:
            client = QLocalSocket()
            client.connectToServer(name)
            client.waitForConnected(1000)
        return 0

    from controller import Controller
    store.setup()
    controller = Controller(app)
    signal = QLocalServer()
    signal.setSocketOptions(QLocalServer.UserAccessOption)

    def reopen():
        client = signal.nextPendingConnection()
        if client:
            client.disconnectFromServer()
            client.deleteLater()
            controller.hub.reopen()

    signal.newConnection.connect(reopen)
    signal.listen(name)
    if not background:
        controller.hub.open_page()
    try:
        return app.exec()
    finally:
        signal.close()
        controller.close()
        lock.unlock()


if __name__ == "__main__":
    raise SystemExit(main())
