"""Additive vhost composition (specs cockpit-endpoint, design D4).

The converge declares two caller vhosts beside the role's cockpit
endpoint: `foreign.<domain>` (custom volume + default_host) and a
stale entry colliding with cockpit_public_hostname. If the role ever
hands tcharl.reverse_proxy only its own vhost list again, the
nginx-proxy container is recreated without the foreign mount and
DEFAULT_HOST, and the collision entry's volume reappears.
"""
import os
import json

import pytest

DOMAIN = os.environ.get("MOLECULE_DOMAIN", "cockpit.test")


def _only(host, group):
    if group not in host.ansible.get_variables()["group_names"]:
        pytest.skip("not a %s node" % group)


def _inspect_nginx_proxy(host):
    with host.sudo():
        out = host.run("docker inspect nginx-proxy").stdout
    return json.loads(out)[0]


def _mount_destinations(host):
    return {m["Destination"] for m in _inspect_nginx_proxy(host)["Mounts"]}


def _vhosts_dir(host):
    for mount in _inspect_nginx_proxy(host)["Mounts"]:
        if mount["Destination"] == "/etc/nginx/vhost.d":
            return mount["Source"]
    pytest.fail("nginx-proxy has no /etc/nginx/vhost.d mount")


def test_foreign_vhost_volume_mount_survives(host):
    _only(host, "reverse_proxy")
    # The defect: passing only the role's list stripped every caller
    # vhost's volumes when docker_container recreated nginx-proxy.
    assert "/mnt/foreign-cockpit-fixture" in _mount_destinations(host)


def test_default_host_env_still_foreign(host):
    _only(host, "reverse_proxy")
    # DEFAULT_HOST is derived from the same list: it must still name the
    # caller's vhost, proving the full set reached nginx-proxy.yml.
    env = _inspect_nginx_proxy(host)["Config"]["Env"]
    assert f"DEFAULT_HOST=foreign.{DOMAIN}" in env


def test_collision_entry_volume_never_mounted(host):
    _only(host, "reverse_proxy")
    # Role wins on name collision: the superseded caller entry is dropped
    # wholesale, so its custom volume must not reach the container.
    assert "/mnt/collision-fixture" not in _mount_destinations(host)


def test_foreign_and_cockpit_vhost_files_coexist(host):
    _only(host, "reverse_proxy")
    vhosts = _vhosts_dir(host)
    for name in (
        f"foreign.{DOMAIN}",
        f"foreign.{DOMAIN}_location",
        f"cockpit.{DOMAIN}",
        f"cockpit.{DOMAIN}_location",
    ):
        assert host.file(vhosts + "/" + name).exists


def test_cockpit_location_carries_role_contract(host):
    _only(host, "reverse_proxy")
    # The rendered location is the role's verified-TLS definition, not the
    # colliding stale entry's plain-http one.
    with host.sudo():
        content = host.file(
            _vhosts_dir(host) + f"/cockpit.{DOMAIN}_location"
        ).content.decode()
    assert "proxy_ssl_trusted_certificate /etc/nginx/certs/ca.crt" in content
    assert f"proxy_ssl_name cockpit.{DOMAIN}" in content
    assert "127.0.0.1:82" not in content
    # D6: the console's websocket and event stream need the contract's
    # additional_nginx_headers; the template only emits them from that key.
    assert "proxy_http_version 1.1" in content
    assert "proxy_set_header Upgrade $http_upgrade" in content
    assert 'proxy_set_header Connection "upgrade"' in content
    assert "proxy_buffering off" in content
    assert "gzip off" in content
