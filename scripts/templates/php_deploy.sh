#!/usr/bin/env bash
# DeployEase Predefined Template: PHP Application (v1.0.0)
# Provisions Apache2, PHP + required extensions, MySQL client, Git, repo clone, permissions, vhost.
set -euo pipefail

APP_NAME="${APP_NAME:-php-app}"
REPO_URL="${REPO_URL:-}"
BRANCH="${BRANCH:-main}"
APP_PORT="${APP_PORT:-80}"
DEPLOY_DIR="/var/www/${APP_NAME}"

echo "[DeployEase] Updating system packages..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -y

echo "[DeployEase] Installing Apache, PHP, required extensions, MySQL client, and Git..."
apt-get install -y apache2 php libapache2-mod-php php-mysql php-curl php-gd php-mbstring php-xml php-zip mysql-client git unzip

echo "[DeployEase] Cloning application repository (${BRANCH})..."
rm -rf "${DEPLOY_DIR}"
git clone --depth 1 --branch "${BRANCH}" "${REPO_URL}" "${DEPLOY_DIR}"

if [ -f /etc/deployease/app.env ]; then
    cp /etc/deployease/app.env "${DEPLOY_DIR}/.env"
    chmod 640 "${DEPLOY_DIR}/.env"
fi

echo "[DeployEase] Setting directory permissions..."
chown -R www-data:www-data "${DEPLOY_DIR}"
find "${DEPLOY_DIR}" -type d -exec chmod 755 {} \;
find "${DEPLOY_DIR}" -type f -exec chmod 644 {} \;

echo "[DeployEase] Configuring Apache VirtualHost..."
a2enmod rewrite headers
cat > "/etc/apache2/sites-available/${APP_NAME}.conf" <<EOF
<VirtualHost *:${APP_PORT}>
    ServerName _
    DocumentRoot ${DEPLOY_DIR}
    <Directory ${DEPLOY_DIR}>
        Options -Indexes +FollowSymLinks
        AllowOverride All
        Require all granted
    </Directory>
    ErrorLog \${APACHE_LOG_DIR}/${APP_NAME}_error.log
    CustomLog \${APACHE_LOG_DIR}/${APP_NAME}_access.log combined
</VirtualHost>
EOF

a2dissite 000-default.conf || true
a2ensite "${APP_NAME}.conf"
systemctl enable apache2
systemctl restart apache2
echo "[DeployEase] PHP application deployed successfully."
