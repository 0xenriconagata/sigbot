from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[1] / "deploy"


def test_the_feed_service_is_hardened_like_the_bot():
    bot = (DEPLOY / "sigbot.service").read_text()
    feed = (DEPLOY / "sigbot-feed.service").read_text()
    for line in ("User=sigbot", "WorkingDirectory=/opt/sigbot", "Restart=always", "RestartPreventExitStatus=2",
                 "NoNewPrivileges=true", "ProtectSystem=strict", "ProtectHome=true",
                 "ReadWritePaths=/opt/sigbot/data", "UMask=0077"):
        assert line in bot and line in feed
    assert "ExecStart=/opt/sigbot/.venv/bin/sigbot feed\n" in feed and "MemoryMax=300M" in feed


def test_the_install_handles_both_services():
    script = (DEPLOY / "install.sh").read_text()
    assert 'UNITS="sigbot sigbot-feed"' in script and "deploy/sigbot-feed.service" in script
