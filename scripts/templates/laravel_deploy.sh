#!/usr/bin/env bash
# DeployEase Predefined Template: Laravel Application (v1.0.0)
# Provisions PHP + extensions, Composer, Git, dependencies, .env config, permissions, Apache vhost.
set -euo pipefail

APP_NAME="${APP_NAME:-laravel-app}"
REPO_URL="${REPO_URL:-}"
BRANCH="${BRANCH:-main}"
APP_PORT="${APP_PORT:-80}"
DEPLOY_DIR="/var/www/${APP_NAME}"

export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y apache2 php libapache2-mod-php php-cli php-mysql php-mbstring php-xml php-curl php-zip php-bcmath php-intl git unzip curl

echo "[DeployEase] Installing Composer..."
if ! command -v composer >/dev/null 2>&1; then
    curl -sS https://getcomposer.org/installer | php -- --install-dir=/usr/local/bin --filename=composer
fi

echo "[DeployEase] Cloning Laravel repository (${BRANCH})..."
rm -rf "${DEPLOY_DIR}"
git clone --depth 1 --branch "${BRANCH}" "${REPO_URL}" "${DEPLOY_DIR}"
cd "${DEPLOY_DIR}"

echo "[DeployEase] Installing Composer dependencies..."
COMPOSER_ALLOW_SUPERUSER=1 composer install --no-dev --optimize-autoloader --no-interaction

echo "[DeployEase] Applying environment configuration..."
if [ -f /etc/deployease/app.env ]; then
    cp /etc/deployease/app.env "${DEPLOY_DIR}/.env"
elif [ -f "${DEPLOY_DIR}/.env.example" ] && [ ! -f "${DEPLOY_DIR}/.env" ]; then
    cp "${DEPLOY_DIR}/.env.example" "${DEPLOY_DIR}/.env"
fi
chmod 640 "${DEPLOY_DIR}/.env" || true

if grep -q "^APP_KEY=$" "${DEPLOY_DIR}/.env" 2>/dev/null; then
    php artisan key:generate --force || true
fi

php artisan config:cache || true
php artisan route:cache || true

echo "[DeployEase] Setting Laravel storage and cache permissions..."
chown -R www-data:www-data "${DEPLOY_DIR}"
chmod -R 775 "${DEPLOY_DIR}/storage" "${DEPLOY_DIR}/bootstrap/cache"

echo "[DeployEase] Configuring Apache VirtualHost pointing to /public..."
a2enmod rewrite headers
cat > "/etc/apache2/sites-available/${APP_NAME}.conf" <<EOF
<VirtualHost *:${APP_PORT}>
    ServerName _
    DocumentRoot ${DEPLOY_DIR}/public
    <Directory ${DEPLOY_DIR}/public>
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
echo "[DeployEase] Laravel application deployed successfully."
