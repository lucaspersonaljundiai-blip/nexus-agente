import socket, sys, unittest
_original = socket.socket.connect
def local_only(sock, address):
    if not isinstance(address, tuple) or address[0] != "127.0.0.1":
        raise AssertionError("External network forbidden")
    return _original(sock, address)
socket.socket.connect = local_only
socket.socket.connect_ex = lambda *a, **k: (_ for _ in ()).throw(AssertionError("connect_ex forbidden"))
modules = ["test_google_oauth_pg_storage", "test_google_oauth_pg_preflight","test_google_oauth_backend_http", "test_google_oauth_callback_offline", "test_google_oauth_official_exchange", "test_google_oauth_readonly_preflight"]
result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromNames(modules))
sys.exit(not result.wasSuccessful())
