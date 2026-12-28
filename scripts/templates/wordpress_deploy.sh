#!/usr/bin/env bash
# DeployEase Predefined Template: WordPress Application (v1.0.0)
# Provisions Apache, PHP extensions, WordPress download, wp-config setup, permissions, vhost.
# Uses the application's configured database connection environment variables.
set -euo pipefail

APP_NAME="${APP_NAME:-wordpress-app}"
APP_PORT="${APP_PORT:-80}"
DEPLOY_DIR="/var/www/${APP_NAME}"

export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y apache2 php libapache2-mod-php php-mysql php-curl php-gd php-mbstring php-xml php-xmlrpc php-soap php-intl php-zip curl tar mysql-client

echo "[DeployEase] Downloading WordPress latest package..."
mkdir -p "${DEPLOY_DIR}"
curl -fsSL https://wordpress.org/latest.tar.gz -o /tmp/wordpress.tar.gz
tar -xzf /tmp/wordpress.tar.gz -C /tmp
cp -a /tmp/wordpress/. "${DEPLOY_DIR}/"
rm -rf /tmp/wordpress /tmp/wordpress.tar.gz

echo "[DeployEase] Configuring wp-config.php from environment variables..."
if [ -f /etc/deployease/app.env ]; then
    # shellcheck disable=SC1091
    source /etc/deployease/app.env
fi

cp "${DEPLOY_DIR}/wp-config-sample.php" "${DEPLOY_DIR}/wp-config.php"
sed -i "s/database_name_here/${DATABASE_NAME:-wordpress}/" "${DEPLOY_DIR}/wp-config.php"
sed -i "s/username_here/${DATABASE_USER:-wp_user}/" "${DEPLOY_DIR}/wp-config.php"
sed -i "s/password_here/${DATABASE_PASSWORD:-change_me}/" "${DEPLOY_DIR}/wp-config.php"
sed -i "s/localhost/${DATABASE_HOST:-127.0.0.1}/" "${DEPLOY_DIR}/wp-config.php"

echo "[DeployEase] Setting WordPress file permissions..."
chown -R www-data:www-data "${DEPLOY_DIR}"
find "${DEPLOY_DIR}" -type d -exec chmod 755 {} \;
find "${DEPLOY_DIR}" -type f -exec chmod 644 {} \;
chmod 640 "${DEPLOY_DIR}/wp-config.php"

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
echo "[DeployEase] WordPress application deployed successfully."
