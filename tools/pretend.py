"""A disposable gateway and one pretend Claude account for the short checks."""
import contextlib, json, pathlib, secrets, sys, tempfile

import owner
sys.path.insert(0, str(owner.BIN.parents[1] / "parity"))
import world


class Claude(world.World):
    # Speak plain HTTP directly on loopback. No DNS, CONNECT or certificate needed.
    def certs(self): pass

    def answer(self, handler, host, raw):
        super().answer(handler, world.CLAUDE, raw)


def message(text, stream=False):
    return {"model": "claude-opus-5-6", "max_tokens": 50, "stream": stream,
            "messages": [{"role": "user", "content": text}]}


@contextlib.contextmanager
def gateway(more="", provider=Claude):
    with tempfile.TemporaryDirectory(prefix="gateway-") as tmp:
        folder = pathlib.Path(tmp)
        auth = folder / "auth"
        auth.mkdir()
        net = provider(folder)
        try:
            doc = net.login(auth, "claude-test", "claude")
            credential = secrets.token_urlsafe(24) + '/+"' + secrets.token_urlsafe(24)
            net.tokens[credential] = net.tokens.pop(doc["access_token"])
            doc.update(access_token=credential, base_url=net.url, proxy_url="direct")
            (auth / "claude-test.json").write_text(json.dumps(doc))
            key = secrets.token_urlsafe(24) + '/+"' + secrets.token_urlsafe(24)
            proxy = owner.Proxy(folder, secret="management: {disable-control-panel: true}\n",
                                keys=json.dumps([key]), more=f"requests: {{proxy-url: '{net.url}'}}\n{more}")
            headers = {"authorization": "Bearer " + key, "content-type": "application/json"}
            yield proxy, net, headers, credential
        finally:
            net.server.shutdown()
            net.server.server_close()
