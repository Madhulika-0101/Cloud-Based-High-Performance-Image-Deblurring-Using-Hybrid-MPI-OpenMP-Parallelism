#!/usr/bin/env bash
# ==============================================================================
# scripts/deploy_ec2.sh
# Production bare-metal deployment script for Ubuntu 22.04 / 24.04 on AWS EC2
# ==============================================================================
set -euo pipefail

echo "================================================================="
echo "   AWS EC2 Ubuntu Setup for Cloud-Based HPC Image Deblurring"
echo "================================================================="

# 1. Update system packages
echo "[1/8] Updating apt packages..."
sudo apt update -y && sudo apt upgrade -y

# 2. Install system build tools, OpenMP, CMake, and OpenMPI
echo "[2/8] Installing build-essential, CMake, OpenMPI, and system libraries..."
sudo apt install -y \
    build-essential \
    cmake \
    git \
    pkg-config \
    libopenmpi-dev \
    openmpi-bin \
    libgomp1 \
    libgl1 \
    libglib2.0-0 \
    curl \
    nginx \
    python3 \
    python3-pip \
    python3-venv \
    python3-dev

# 3. Install Node.js 22 LTS (for frontend build)
echo "[3/8] Installing Node.js LTS..."
if ! command -v node >/dev/null 2>&1; then
    curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
    sudo apt install -y nodejs
fi
echo "Node.js: $(node --version), npm: $(npm --version)"

# 4. Setup Python Virtual Environment
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${APP_DIR}"

echo "[4/8] Creating Python virtual environment in ${APP_DIR}/.venv..."
python3 -m venv .venv
source .venv/bin/activate

pip install --upgrade pip setuptools wheel
pip install -r requirements-linux.txt

# 5. Build C++ OpenMP Extension
echo "[5/8] Compiling deblur_kernels C++/OpenMP extension..."
bash scripts/build_linux.sh

# 6. Build React Frontend
echo "[6/8] Building production frontend bundle..."
cd "${APP_DIR}/frontend"
npm ci
npm run build
cd "${APP_DIR}"

# 7. Configure Nginx Reverse Proxy
echo "[7/8] Configuring Nginx reverse proxy and web root..."
sudo mkdir -p /var/www/cloud-hpc-deblur
sudo cp -r "${APP_DIR}/frontend/dist/"* /var/www/cloud-hpc-deblur/
sudo cp "${APP_DIR}/scripts/nginx-baremetal.conf" /etc/nginx/sites-available/cloud-hpc-deblur
sudo ln -sf /etc/nginx/sites-available/cloud-hpc-deblur /etc/nginx/sites-enabled/
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx

# 8. Setup Systemd Service with dynamic path substitution
echo "[8/8] Installing and configuring systemd service..."
sudo mkdir -p "${APP_DIR}/outputs/jobs" "${APP_DIR}/outputs/images" "${APP_DIR}/results/plots"
sudo chown -R "${USER}:${USER}" "${APP_DIR}/outputs" "${APP_DIR}/results"

sed -e "s|/home/ubuntu/Cloud-HPC-Image-Deblurring|${APP_DIR}|g" \
    -e "s|User=ubuntu|User=${USER}|g" \
    "${APP_DIR}/scripts/cloud-hpc-deblur.service" | sudo tee /etc/systemd/system/cloud-hpc-deblur.service > /dev/null

sudo systemctl daemon-reload
sudo systemctl enable cloud-hpc-deblur
sudo systemctl restart cloud-hpc-deblur

echo "================================================================="
echo "   Deployment Complete! Service active on systemd & Nginx."
echo "   Backend Status: sudo systemctl status cloud-hpc-deblur"
echo "   Nginx Status:   sudo systemctl status nginx"
echo "================================================================="
