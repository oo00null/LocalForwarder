# Mimo Local Forwarder

[English Documentation](README_en.md)

一个轻量级的 Python 本地请求转发工具，主要用于将 `mimo-v2.5-pro` 模型的请求（或其他本地 HTTPS/HTTP 流量）透明转发给 Claude 的本地或远程服务。

## 功能特性

- **应用透明转发**：支持流式响应传输，不做不必要的 Body 篡改。
- **配置驱动**：使用 `config.json` 即可完成代理配置和鉴权管理。
- **HTTPS/TLS 支持**：支持挂载本地自签证书以接收 HTTPS 请求，满足严格的客户端加密要求。

## 原理解析

本地搭建一个代理服务器，接收通过 HTTP 或 HTTPS 发来的流量，根据配置将其原样转发到设定的 Claude 目标地址（例如 `localhost:<端口>` 或 官方 API）。

## 快速打包与部署

### 1. 基础环境
请先确保已安装 Python 3.7+。

### 2. 克隆项目 & 安装依赖
```bash
git clone https://github.com/your-username/mimo-forwarder.git
cd mimo-forwarder
# 如果有 requirements.txt, 建议使用虚拟环境
pip install -r requirements.txt
```

### 3. 配置服务器 (`config.json`)
确保在项目根目录正确配置了端口和目标转发地址：
```json
{
  "port": 32200,
  "target_url": "http://localhost:<你的Claude服务端口>",
  "tls_enabled": false
}
```

### 4. 启动转发服务
```bash
python app.py
```
> 目前，你的代理服务器已在 `http://127.0.0.1:32200` 监听。所有给到该地址的 request，都会转发给你的 Claude！

---

## 进阶与安全（配置 Certs / HTTPS）

如果客户端限制或者强依赖请求必须使用 `https://`，你可以利用本地签发证书 (certs) 启用此功能。

### 推荐方法：使用 mkcert (受信任的局域签发)
`mkcert` 可以帮助你在本地一键生成并信任自签根证书。

```bash
# 安装并信任本地 CA
mkcert -install

# 生成指定域的证书
mkdir certs
mkcert -key-file certs/localhost-key.pem -cert-file certs/localhost.pem 127.0.0.1 localhost
```

### 替代方法：OpenSSL（未信任验证）
```bash
mkdir certs
openssl req -x509 -newkey rsa:2048 -keyout certs/localhost-key.pem -out certs/localhost.pem -days 365 -nodes -subj "/CN=localhost"
```

### 启用 HTTPS
在生成了对应的 `pem` 证书和密钥之后，更新 `config.json` 即可：
```json
{
  "tls_enabled": true,
  "tls_cert_file": "certs/localhost.pem",
  "tls_key_file": "certs/localhost-key.pem"
}
```

重新启动程序 `python app.py`。
- 测试地址: `https://127.0.0.1:32200`
- 健康检查（若已提供）: `https://127.0.0.1:32200/health`

## 注意事项
- 本转发不进行 MITM（中间人解密重重签），它只负责让你的本地域名接受 HTTPS 并转发后端。
- 若 `tls_enabled = false`，仅能在被授权的不安全环境下使用 (HTTP)。
