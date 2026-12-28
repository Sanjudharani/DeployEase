#!/usr/bin/env bash
# DeployEase Predefined Template: Node.js Application (v1.0.0)
# Provisions Node.js LTS, npm, Git, dependencies, PM2 process manager, and Nginx reverse proxy.
set -euo pipefail

APP_NAME="${APP_NAME:-node-app}"
REPO_URL="${REPO_URL:-}"
BRANCH="${BRANCH:-main}"
APP_PORT="${APP_PORT:-3000}"
START_CMD="${START_CMD:-npm start}"
DEPLOY_DIR="/opt/deployease/${APP_NAME}"

export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y curl git nginx build-essential

echo "[DeployEase] Installing Node.js 20 LTS and PM2..."
curl -fsSL https://deb.nodesource.com/setup_20.x | bash -
apt-get install -y nodejs
npm install -g pm2

echo "[DeployEase] Cloning Node.js repository (${BRANCH})..."
mkdir -p /opt/deployease
rm -rf "${DEPLOY_DIR}"
git clone --depth 1 --branch "${BRANCH}" "${REPO_URL}" "${DEPLOY_DIR}"
cd "${DEPLOY_DIR}"

echo "[DeployEase] Installing NPM dependencies..."
if [ -f package-lock.json ]; then
    npm ci --omit=dev
else
    npm install --omit=dev
fi

if [ -f /etc/deployease/app.env ]; then
    cp /etc/deployease/app.env "${DEPLOY_DIR}/.env"
    chmod 640 "${DEPLOY_DIR}/.env"
fi

echo "[DeployEase] Starting application with PM2..."
pm2 delete "${APP_NAME}" >/dev/null 2>&1 || true
PORT="${APP_PORT}" pm2 start bash --name "${APP_NAME}" -- -c "${START_CMD}"
pm2 save
pm2 startup systemd -u root --hp /root || true

echo "[DeployEase] Configuring Nginx reverse proxy..."
cat > "/etc/nginx/sites-available/${APP_NAME}" <<EOF
server {
    listen 80;
    server_name _;
    location / {
        proxy_pass http://127.0.0.1:${APP_PORT};
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection 'upgrade';
        proxy_set_header Host \$host;
        proxy_cache_bypass \$http_upgrade;
    }
}
EOF

rm -f /etc/nginx/sites-enabled/default
ln -sf "/etc/nginx/sites-available/${APP_NAME}" "/etc/nginx/sites-enabled/${APP_NAME}"
nginx -t
systemctl enable nginx
systemctl restart nginx
echo "[DeployEase] Node.js application deployed successfully."
