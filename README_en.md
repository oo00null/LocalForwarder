# Mimo Local Forwarder

[中文文档](README.md)

A lightweight Python local request forwarding tool, primarily used to transparently forward requests (or other local HTTPS/HTTP traffic) to upper-level services like Claude or Mimo API dynamically.

## Features

- **Transparent Application Forwarding**: Supports streaming response transmission seamlessly out of the box.
- **Configuration Driven**: Complete proxy configuration and authentication management simply by editing `config.json`.
- **HTTPS/TLS Support**: Supports mounting local self-signed certificates to receive local HTTPS requests, meeting strict client encryption requirements (e.g., Claude Desktop).
- **GUI & System Tray**: Comes with a graphical user interface and supports minimizing to the system tray for silent background running.

## Principles

Set up a local proxy server to receive incoming HTTP or HTTPS traffic, intercepting specific payloads (such as dynamically replacing model names like modifying Claude requests to `mimo-v2.5-pro`), and then forwarding it to the configured target upstream address (e.g., official API or gateway) based on the settings.

## Quick Start & Deployment

### 1. Prerequisites
Please ensure Python 3.7+ is installed if running from source. (No local Python environment is required if you are using the pre-compiled `.exe`)

### 2. Clone the Project & Install Dependencies
```bash
git clone https://github.com/your-username/mimo-forwarder.git
cd mimo-forwarder
# Recommended to use a virtual environment
pip install -r requirements.txt
```

### 3. Configure the Server (`config.json`)
Ensure the port and target forwarding address are correctly configured in your root directory. The application will auto-generate one upon its first launch if it's missing:
```json
{
    "listen_host": "127.0.0.1",
    "listen_port": 35021,
    "upstream_base_url": "https://token-plan-sgp.xiaomimimo.com/anthropic",
    "tls_enabled": false
}
```

### 4. Start the Service
Double-click `mimo-forwarder.exe` and click **"Start Service"**, or run from source:
```bash
python app.py
```
> Currently, your proxy server is listening at `http://127.0.0.1:35021`. All requests reaching this address will be processed and forwarded to the target API!

---

## Advanced & Security (Configuring Certs / HTTPS)

If the client application strictly restricts or relies on requests using `https://`, you can utilize locally signed certificates (certs) to enable this feature.

### Recommended Method: Use mkcert (Trusted Local Signing)
`mkcert` can help you generate locally trusted self-signed root certificates with one click.

```bash
# Install and trust the local CA
mkcert -install

# Generate certificates for a specific domain
mkdir certs
mkcert -key-file certs/localhost-key.pem -cert-file certs/localhost.pem 127.0.0.1 localhost
```

### Alternative Method: OpenSSL (Untrusted Verification)
```bash
mkdir certs
openssl req -x509 -newkey rsa:2048 -keyout certs/localhost-key.pem -out certs/localhost.pem -days 365 -nodes -subj "/CN=localhost"
```

### Enable HTTPS
After generating the corresponding `.pem` certificates and private key, just update `config.json`:
```json
{
  "tls_enabled": true,
  "tls_cert_file": "certs/localhost.pem",
  "tls_key_file": "certs/localhost-key.pem"
}
```

Restart the application.
- Test Address: `https://127.0.0.1:35021`
- Health Check: `https://127.0.0.1:35021/health`

## Notes
- This forwarder only allows your local domain to accept HTTPS and proxy the traffic payload securely to the backend.
- If `tls_enabled = false`, it can only be used in authorized insecure environments that allow HTTP.