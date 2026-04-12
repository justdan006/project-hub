#!/bin/bash
# ═══════════════════════════════════════════════════════════════
#  ONE-CLICK SETUP — Run this on your Hostinger VPS
#  Just paste this one line into your VPS terminal:
#
#    bash setup_hostinger.sh
#
# ═══════════════════════════════════════════════════════════════

echo ""
echo "  ╔═══════════════════════════════════════════╗"
echo "  ║   PROJECT HUB — Hostinger VPS Setup       ║"
echo "  ╚═══════════════════════════════════════════╝"
echo ""

# Step 1: Install Python + pip + nginx
echo "[1/6] Installing system packages..."
sudo apt update -y && sudo apt install -y python3 python3-pip python3-venv nginx certbot python3-certbot-nginx

# Step 2: Create project directory
echo "[2/6] Setting up project folder..."
mkdir -p /var/www/projecthub
cp -r ./* /var/www/projecthub/
cd /var/www/projecthub

# Step 3: Create virtual environment + install dependencies
echo "[3/6] Installing Python dependencies..."
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install flask gunicorn pandas numpy requests

# Step 4: Create systemd service (auto-starts on reboot)
echo "[4/6] Creating system service..."
sudo tee /etc/systemd/system/projecthub.service > /dev/null <<'SERVICE'
[Unit]
Description=Project Hub Flask App
After=network.target

[Service]
User=root
WorkingDirectory=/var/www/projecthub
ExecStart=/var/www/projecthub/venv/bin/gunicorn app:app --bind 127.0.0.1:8888 --workers 2 --threads 4 --timeout 300
Restart=always
RestartSec=5
Environment=FINNHUB_KEY=d7aiu8hr01qmvlmg50u0d7aiu8hr01qmvlmg50ug

[Install]
WantedBy=multi-user.target
SERVICE

sudo systemctl daemon-reload
sudo systemctl enable projecthub
sudo systemctl start projecthub

# Step 5: Configure Nginx reverse proxy
echo "[5/6] Configuring Nginx..."
echo ""
read -p "  Enter your domain (e.g., mysite.com): " DOMAIN

sudo tee /etc/nginx/sites-available/projecthub > /dev/null <<NGINX
server {
    listen 80;
    server_name ${DOMAIN} www.${DOMAIN};

    location / {
        proxy_pass http://127.0.0.1:8888;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_read_timeout 300s;
    }
}
NGINX

sudo ln -sf /etc/nginx/sites-available/projecthub /etc/nginx/sites-enabled/
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl restart nginx

# Step 6: SSL certificate (HTTPS)
echo "[6/6] Setting up HTTPS..."
sudo certbot --nginx -d ${DOMAIN} -d www.${DOMAIN} --non-interactive --agree-tos --email admin@${DOMAIN} || echo "  (SSL setup may need manual step — see below)"

echo ""
echo "  ╔═══════════════════════════════════════════╗"
echo "  ║   DONE! Your site is live at:             ║"
echo "  ║   https://${DOMAIN}                        "
echo "  ║                                           ║"
echo "  ║   Useful commands:                        ║"
echo "  ║   sudo systemctl restart projecthub       ║"
echo "  ║   sudo systemctl status projecthub        ║"
echo "  ║   sudo journalctl -u projecthub -f        ║"
echo "  ╚═══════════════════════════════════════════╝"
echo ""
