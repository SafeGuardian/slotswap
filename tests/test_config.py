import pytest

from slotswap.config import EXAMPLE, ConfigError, load


def write(tmp_path, text, files=("app",)):
    for f in files:
        (tmp_path / f).mkdir(exist_ok=True)
    p = tmp_path / "deploy.toml"
    p.write_text(text)
    return p


BASE = 'name = "app"\ninclude = ["app"]\n[service]\nexec = "{current}/bin/app"\n'


def test_example_parses(tmp_path):
    (tmp_path / "pyproject.toml").write_text("")
    c = load(write(tmp_path, EXAMPLE.format(name="app")))
    assert c.name == "app" and c.prefix == "/opt/app" and c.user == "app" and c.sockets[0].name == "web"
    assert "pip install" in c.install and c.health_url.endswith("/health")


def test_defaults(tmp_path):
    c = load(write(tmp_path, BASE))
    assert (c.data, c.drain_signal, c.drain_timeout, c.backup_keep) == ("/var/lib/app", "USR1", 900, 10)


@pytest.mark.parametrize("text,msg", [
    (BASE + "typo = 1\n", "unknown key"),
    (BASE.replace('name = "app"', 'name = "a b"'), "name must be set"),
    (BASE.replace('["app"]', '["../x"]'), "outside"),
    (BASE + "sockets = [{name = 'w', listen = '1'}, {name = 'w', listen = '2'}]\n", "unique"),
    (BASE + "[drain]\nsignal = 'KILL'\n", "drain.signal"),
    ('name = "app"\ninclude = ["app"]\n', "exec must be set"),
])
def test_errors(tmp_path, text, msg):
    with pytest.raises(ConfigError, match=msg):
        load(write(tmp_path, text))


def test_set_overrides(tmp_path):
    c = load(write(tmp_path, BASE), ["service.user=web", "drain.timeout=5", "service.replaces=['old.service']", "backup.enabled=false"])
    assert (c.user, c.drain_timeout, c.replaces, c.backup) == ("web", 5, ["old.service"], False)
