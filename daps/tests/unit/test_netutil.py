import pytest

from daps import netutil


@pytest.mark.parametrize("addr", ["0.0.0.0", "::", "", "localhost", "8.8.8.8", "example.org", "224.0.0.1"])
def test_refuses_public_or_wildcard(addr):
    with pytest.raises(netutil.BindRefused):
        netutil.check_bind_address(addr)


@pytest.mark.parametrize("addr", ["127.0.0.1", "10.1.2.3", "192.168.0.7", "172.16.4.4", "::1"])
def test_accepts_internal(addr):
    assert netutil.check_bind_address(addr) == addr


def test_extra_internal_ranges_are_opt_in(monkeypatch):
    monkeypatch.delenv("DAPS_INTERNAL_CIDRS", raising=False)
    with pytest.raises(netutil.BindRefused):
        netutil.check_bind_address("100.65.1.2")            # shared address space: not private by default
    monkeypatch.setenv("DAPS_INTERNAL_CIDRS", "100.64.0.0/10")
    assert netutil.check_bind_address("100.65.1.2") == "100.65.1.2"
    with pytest.raises(netutil.BindRefused):                  # the opt-in covers only the declared range
        netutil.check_bind_address("8.8.8.8")
    with pytest.raises(netutil.BindRefused):
        netutil.check_bind_address("0.0.0.0")


def test_port_range_and_ephemeral_rules():
    with pytest.raises(netutil.BindRefused):
        netutil.check_port(8080, (47100, 47199))
    assert netutil.check_port(47150, (47100, 47199)) == 47150
    s = netutil.listen("127.0.0.1", 0)  # ephemeral allowed on loopback (tests)
    assert s.getsockname()[0] == "127.0.0.1"
    s.close()
