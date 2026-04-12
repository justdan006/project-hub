# Deploy to Hostinger VPS — Easy Guide

You need a **Hostinger VPS plan** (the cheapest KVM 1 works fine — ~$5/month).
If you're on shared hosting, you'll need to upgrade to VPS.

---

## THE EASY WAY (5 minutes)

### Step 1 — Get your VPS terminal open
1. Log into hpanel.hostinger.com
2. Go to **VPS** → your VPS → click **"Manage"**
3. Find **"SSH Access"** or **"Browser Terminal"**
4. Click it — you're now in your server's terminal

### Step 2 — Upload the project files
In the terminal, run:
```
sudo apt install -y unzip
cd /root
```
Then upload the `cloud_hub` folder. Easiest way:
- In hPanel, use the **File Manager** to upload `cloud_hub.zip`
- Or use the terminal:
```
# If you put files on GitHub:
git clone https://github.com/YOUR_USERNAME/project-hub.git cloud_hub
cd cloud_hub
```

### Step 3 — Run the setup script
```
cd cloud_hub
chmod +x setup_hostinger.sh
bash setup_hostinger.sh
```
It asks for your domain name, then does everything automatically:
installs Python, sets up the app, configures Nginx, gets HTTPS.

### Step 4 — Point your domain
In hPanel → **Domains** → your domain → **DNS Zone**:
- Set an **A record**: `@` → your VPS IP address
- Set an **A record**: `www` → your VPS IP address

Your VPS IP is shown in hPanel under VPS → Manage → IP Address.

### Step 5 — Done!
Wait 5-10 minutes for DNS to propagate, then visit `https://yourdomain.com`

---

## UPDATING THE SITE LATER

SSH into your VPS and run:
```
cd /var/www/projecthub
# Upload or edit your files
sudo systemctl restart projecthub
```

## ADDING YOUR PROJECT URLS

Edit the service file to add your other project URLs:
```
sudo nano /etc/systemd/system/projecthub.service
```
Add these lines under `[Service]`:
```
Environment=TIKTOK_URL=https://your-tiktok-project.com
Environment=SPORTS_URL=https://your-sports-project.com
Environment=VIDEO_URL=https://your-video-project.com
Environment=APPS_URL=https://your-apps-project.com
```
Then restart:
```
sudo systemctl daemon-reload
sudo systemctl restart projecthub
```

## TROUBLESHOOTING

| Problem | Fix |
|---------|-----|
| Site not loading | `sudo systemctl status projecthub` to check if app is running |
| 502 Bad Gateway | `sudo systemctl restart projecthub` then `sudo systemctl restart nginx` |
| SSL not working | `sudo certbot --nginx -d yourdomain.com` |
| See live logs | `sudo journalctl -u projecthub -f` |
