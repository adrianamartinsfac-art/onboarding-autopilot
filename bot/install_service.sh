#!/bin/bash
# Makes Nimbo Buddy start by itself when the server boots (and restart if it crashes).
# Run once, in a JupyterLab terminal:   bash /root/onboarding/onboarding-autopilot/bot/install_service.sh
# Undo:  systemctl disable --now nimbo-buddy && rm /etc/systemd/system/nimbo-buddy.service
set -e
BOT=/root/onboarding/onboarding-autopilot/bot

cat > /etc/systemd/system/nimbo-buddy.service <<EOF
[Unit]
Description=Nimbo Buddy Slack bot (Socket Mode: outbound only, no open ports)
After=network-online.target
Wants=network-online.target

[Service]
WorkingDirectory=$BOT
ExecStart=$BOT/.venv/bin/python nimbo_buddy.py
Restart=on-failure
RestartSec=10
StandardOutput=append:$BOT/logs/bot.log
StandardError=append:$BOT/logs/bot.log
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full

[Install]
WantedBy=multi-user.target
EOF

pkill -f "python nimbo_buddy.py$" || true      # stop the manually started copy
sleep 2
systemctl daemon-reload
systemctl enable --now nimbo-buddy
sleep 8
echo "Enabled on boot: $(systemctl is-enabled nimbo-buddy)"
echo "Running now:     $(systemctl is-active nimbo-buddy)"
tail -2 $BOT/logs/bot.log
