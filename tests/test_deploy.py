from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[1] / "deploy"


def test_the_feed_and_dashboard_services_are_hardened_like_the_bot():
    bot = (DEPLOY / "sigbot.service").read_text()
    feed = (DEPLOY / "sigbot-feed.service").read_text()
    dash = (DEPLOY / "sigbot-dash.service").read_text()
    for line in ("User=sigbot", "WorkingDirectory=/opt/sigbot", "Restart=always", "RestartPreventExitStatus=2",
                 "NoNewPrivileges=true", "ProtectSystem=strict", "ProtectHome=true",
                 "ReadWritePaths=/opt/sigbot/data", "UMask=0077"):
        assert line in bot and line in feed and line in dash, line
    assert "ExecStart=/opt/sigbot/.venv/bin/sigbot feed\n" in feed and "MemoryMax=300M" in feed
    assert "ExecStart=/opt/sigbot/.venv/bin/sigbot dash\n" in dash
    for line in ("MemoryMax=150M", "CPUQuota=25%", "IPAddressDeny=any", "IPAddressAllow=localhost"):
        assert line in dash, line


def test_the_install_handles_all_three_services():
    script = (DEPLOY / "install.sh").read_text()
    assert 'UNITS="sigbot sigbot-feed sigbot-dash"' in script
    assert "cp deploy/sigbot.service deploy/sigbot-feed.service deploy/sigbot-dash.service /etc/systemd/system/" in script
    assert "[ ! -f deploy/sigbot-dash.service ]" in script
    assert "systemctl start sigbot sigbot-feed sigbot-dash" in script
