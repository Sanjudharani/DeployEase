-- =============================================================================
-- DeployEase MySQL Database Schema (Version 1.0)
-- Aligned with SRS Section 6: Database Design (12 core tables + platform_settings)
-- =============================================================================

CREATE DATABASE IF NOT EXISTS deployease
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;

USE deployease;

-- 6.1 Users Table
CREATE TABLE IF NOT EXISTS users (
    id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    email VARCHAR(190) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    role VARCHAR(32) NOT NULL DEFAULT 'developer',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    reset_token_hash VARCHAR(255) NULL,
    reset_token_expires_at DATETIME NULL,
    last_login_at DATETIME NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_users_role (role)
) ENGINE=InnoDB;

-- 6.3 Deployment Templates Table
CREATE TABLE IF NOT EXISTS deployment_templates (
    id INT AUTO_INCREMENT PRIMARY KEY,
    template_name VARCHAR(120) NOT NULL UNIQUE,
    application_type VARCHAR(64) NOT NULL,
    description TEXT NULL,
    script_path VARCHAR(255) NULL,
    script_content LONGTEXT NULL,
    version VARCHAR(32) NOT NULL DEFAULT '1.0.0',
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    is_system BOOLEAN NOT NULL DEFAULT FALSE,
    default_port INT NOT NULL DEFAULT 80,
    required_files_json TEXT NULL,
    packages_json TEXT NULL,
    created_by INT NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_templates_type (application_type),
    INDEX idx_templates_status (status),
    CONSTRAINT fk_templates_creator FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE SET NULL
) ENGINE=InnoDB;

-- 6.2 Applications Table
CREATE TABLE IF NOT EXISTS applications (
    id INT AUTO_INCREMENT PRIMARY KEY,
    app_name VARCHAR(120) NOT NULL,
    description TEXT NULL,
    repository_url TEXT NOT NULL,
    branch_name VARCHAR(120) NOT NULL DEFAULT 'main',
    deployment_type VARCHAR(64) NOT NULL,
    template_id INT NULL,
    application_port INT NOT NULL DEFAULT 80,
    status VARCHAR(32) NOT NULL DEFAULT 'Registered',
    environment VARCHAR(32) NOT NULL DEFAULT 'development',
    github_token_encrypted TEXT NULL,
    health_check_path VARCHAR(120) NOT NULL DEFAULT '/',
    service_status VARCHAR(32) NOT NULL DEFAULT 'Stopped',
    current_deployment_id INT NULL,
    created_by INT NOT NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_apps_status (status),
    INDEX idx_apps_type (deployment_type),
    INDEX idx_apps_owner (created_by),
    CONSTRAINT fk_apps_template FOREIGN KEY (template_id) REFERENCES deployment_templates(id) ON DELETE SET NULL,
    CONSTRAINT fk_apps_creator FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- 6.4 Deployments Table
CREATE TABLE IF NOT EXISTS deployments (
    id INT AUTO_INCREMENT PRIMARY KEY,
    application_id INT NOT NULL,
    template_id INT NULL,
    instance_id VARCHAR(64) NULL,
    public_ip VARCHAR(64) NULL,
    security_group_id VARCHAR(64) NULL,
    region VARCHAR(40) NOT NULL DEFAULT 'us-east-1',
    instance_type VARCHAR(40) NOT NULL DEFAULT 't3.micro',
    ami_id VARCHAR(80) NOT NULL DEFAULT 'ami-ubuntu-2204-lts',
    storage_gb INT NOT NULL DEFAULT 20,
    repository_branch VARCHAR(120) NOT NULL DEFAULT 'main',
    commit_id VARCHAR(64) NULL,
    app_url VARCHAR(255) NULL,
    deployment_status VARCHAR(40) NOT NULL DEFAULT 'Pending',
    progress_pct INT NOT NULL DEFAULT 0,
    current_step VARCHAR(120) NULL,
    error_message TEXT NULL,
    env_keys_snapshot TEXT NULL,
    is_mock BOOLEAN NOT NULL DEFAULT TRUE,
    deployed_by INT NOT NULL,
    deployed_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at DATETIME NULL,
    deployment_duration INT NULL,
    INDEX idx_deployments_app (application_id),
    INDEX idx_deployments_status (deployment_status),
    INDEX idx_deployments_date (deployed_at),
    INDEX idx_deployments_instance (instance_id),
    CONSTRAINT fk_deployments_app FOREIGN KEY (application_id) REFERENCES applications(id) ON DELETE CASCADE,
    CONSTRAINT fk_deployments_template FOREIGN KEY (template_id) REFERENCES deployment_templates(id) ON DELETE SET NULL,
    CONSTRAINT fk_deployments_user FOREIGN KEY (deployed_by) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- 6.5 Deployment Logs Table
CREATE TABLE IF NOT EXISTS deployment_logs (
    id INT AUTO_INCREMENT PRIMARY KEY,
    deployment_id INT NOT NULL,
    stage VARCHAR(64) NULL,
    log_level VARCHAR(16) NOT NULL DEFAULT 'INFO',
    log_content LONGTEXT NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_logs_deployment (deployment_id),
    INDEX idx_logs_level (log_level),
    CONSTRAINT fk_logs_deployment FOREIGN KEY (deployment_id) REFERENCES deployments(id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- 6.6 Environment Configurations Table
CREATE TABLE IF NOT EXISTS environment_configurations (
    id INT AUTO_INCREMENT PRIMARY KEY,
    application_id INT NOT NULL,
    variable_name VARCHAR(128) NOT NULL,
    encrypted_value TEXT NOT NULL,
    is_sensitive BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_app_env_var (application_id, variable_name),
    CONSTRAINT fk_env_app FOREIGN KEY (application_id) REFERENCES applications(id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- 6.7 Health Monitoring Table
CREATE TABLE IF NOT EXISTS health_monitoring (
    id INT AUTO_INCREMENT PRIMARY KEY,
    application_id INT NOT NULL,
    deployment_id INT NULL,
    health_status VARCHAR(24) NOT NULL DEFAULT 'Unknown',
    response_status INT NULL,
    response_time FLOAT NULL,
    error_detail VARCHAR(255) NULL,
    checked_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_health_app_time (application_id, checked_at),
    CONSTRAINT fk_health_app FOREIGN KEY (application_id) REFERENCES applications(id) ON DELETE CASCADE,
    CONSTRAINT fk_health_deployment FOREIGN KEY (deployment_id) REFERENCES deployments(id) ON DELETE SET NULL
) ENGINE=InnoDB;

-- 6.8 Notifications Table
CREATE TABLE IF NOT EXISTS notifications (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    application_id INT NULL,
    deployment_id INT NULL,
    title VARCHAR(160) NOT NULL,
    message TEXT NOT NULL,
    notification_type VARCHAR(32) NOT NULL DEFAULT 'info',
    is_read BOOLEAN NOT NULL DEFAULT FALSE,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_notif_user_read (user_id, is_read),
    CONSTRAINT fk_notif_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    CONSTRAINT fk_notif_app FOREIGN KEY (application_id) REFERENCES applications(id) ON DELETE SET NULL,
    CONSTRAINT fk_notif_deployment FOREIGN KEY (deployment_id) REFERENCES deployments(id) ON DELETE SET NULL
) ENGINE=InnoDB;

-- 6.9 Scheduled Tasks Table
CREATE TABLE IF NOT EXISTS scheduled_tasks (
    id INT AUTO_INCREMENT PRIMARY KEY,
    application_id INT NOT NULL,
    instance_id VARCHAR(64) NOT NULL,
    task_type VARCHAR(16) NOT NULL,
    scheduled_date DATE NOT NULL,
    scheduled_time TIME NOT NULL,
    recurrence VARCHAR(16) NOT NULL DEFAULT 'once',
    is_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    production_authorized BOOLEAN NOT NULL DEFAULT FALSE,
    authorized_by INT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'pending',
    last_run_at DATETIME NULL,
    last_message VARCHAR(255) NULL,
    created_by INT NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_sched_status_date (status, scheduled_date),
    CONSTRAINT fk_sched_app FOREIGN KEY (application_id) REFERENCES applications(id) ON DELETE CASCADE,
    CONSTRAINT fk_sched_creator FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE CASCADE,
    CONSTRAINT fk_sched_auth FOREIGN KEY (authorized_by) REFERENCES users(id) ON DELETE SET NULL
) ENGINE=InnoDB;

-- 6.10 Resource Tracking Table
CREATE TABLE IF NOT EXISTS resource_tracking (
    id INT AUTO_INCREMENT PRIMARY KEY,
    application_id INT NULL,
    deployment_id INT NULL,
    resource_id VARCHAR(80) NOT NULL,
    resource_type VARCHAR(40) NOT NULL,
    resource_name VARCHAR(160) NULL,
    region VARCHAR(40) NOT NULL,
    instance_type VARCHAR(40) NULL,
    resource_status VARCHAR(32) NOT NULL DEFAULT 'running',
    is_shared BOOLEAN NOT NULL DEFAULT FALSE,
    is_platform_managed BOOLEAN NOT NULL DEFAULT TRUE,
    is_mock BOOLEAN NOT NULL DEFAULT TRUE,
    tags_json TEXT NULL,
    owner_id INT NOT NULL,
    terminated_at DATETIME NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_res_app (application_id),
    INDEX idx_res_type_status (resource_type, resource_status),
    INDEX idx_res_id (resource_id),
    CONSTRAINT fk_res_app FOREIGN KEY (application_id) REFERENCES applications(id) ON DELETE SET NULL,
    CONSTRAINT fk_res_deployment FOREIGN KEY (deployment_id) REFERENCES deployments(id) ON DELETE SET NULL,
    CONSTRAINT fk_res_owner FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- 6.11 Activity Logs Table
CREATE TABLE IF NOT EXISTS activity_logs (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NULL,
    activity VARCHAR(255) NOT NULL,
    activity_type VARCHAR(64) NOT NULL DEFAULT 'general',
    application_id INT NULL,
    activity_status VARCHAR(24) NOT NULL DEFAULT 'SUCCESS',
    ip_address VARCHAR(64) NULL,
    details_json TEXT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_activity_user (user_id),
    INDEX idx_activity_type (activity_type),
    INDEX idx_activity_date (created_at),
    CONSTRAINT fk_activity_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL,
    CONSTRAINT fk_activity_app FOREIGN KEY (application_id) REFERENCES applications(id) ON DELETE SET NULL
) ENGINE=InnoDB;

-- 6.12 Rollback Records Table
CREATE TABLE IF NOT EXISTS rollback_records (
    id INT AUTO_INCREMENT PRIMARY KEY,
    application_id INT NOT NULL,
    previous_deployment_id INT NOT NULL,
    target_deployment_id INT NOT NULL,
    requested_by INT NOT NULL,
    rollback_status VARCHAR(32) NOT NULL DEFAULT 'Rollback Pending',
    notes TEXT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at DATETIME NULL,
    INDEX idx_rollback_app (application_id),
    CONSTRAINT fk_rollback_app FOREIGN KEY (application_id) REFERENCES applications(id) ON DELETE CASCADE,
    CONSTRAINT fk_rollback_prev FOREIGN KEY (previous_deployment_id) REFERENCES deployments(id) ON DELETE CASCADE,
    CONSTRAINT fk_rollback_target FOREIGN KEY (target_deployment_id) REFERENCES deployments(id) ON DELETE CASCADE,
    CONSTRAINT fk_rollback_user FOREIGN KEY (requested_by) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- Platform Settings (non-secret runtime defaults managed by Admin)
CREATE TABLE IF NOT EXISTS platform_settings (
    setting_key VARCHAR(80) PRIMARY KEY,
    setting_value VARCHAR(255) NOT NULL,
    description VARCHAR(255) NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB;
