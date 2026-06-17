-- Health Monitor System - MySQL Schema
CREATE DATABASE IF NOT EXISTS health_monitor CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE health_monitor;

CREATE TABLE IF NOT EXISTS patients (
    id INT AUTO_INCREMENT PRIMARY KEY,
    patient_hash VARCHAR(64) NOT NULL UNIQUE,
    age INT,
    gender ENUM('M', 'F', 'O') DEFAULT 'O',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_patient_hash (patient_hash)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS alert_logs (
    id INT AUTO_INCREMENT PRIMARY KEY,
    patient_hash VARCHAR(64) NOT NULL,
    alert_type VARCHAR(50) NOT NULL,
    alert_value VARCHAR(100),
    severity ENUM('warning', 'critical') DEFAULT 'warning',
    message TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_patient_time (patient_hash, created_at),
    INDEX idx_alert_type (alert_type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS reports (
    id INT AUTO_INCREMENT PRIMARY KEY,
    patient_hash VARCHAR(64) NOT NULL,
    report_content TEXT NOT NULL,
    llm_model VARCHAR(50),
    data_range_start DATETIME,
    data_range_end DATETIME,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_patient_reports (patient_hash, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
