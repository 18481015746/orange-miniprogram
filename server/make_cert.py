# -*- coding: utf-8 -*-
"""
生成自签名 HTTPS 证书（仅用于本地测试）。

用法（在 server 目录下执行）：
    python make_cert.py

需要 cryptography：
    pip install cryptography

生成两个文件：
    certs/server.crt   证书
    certs/server.key   私钥（绝对不要提交到公开仓库）

⚠️ 自签名证书浏览器会报警告，这是正常的。
   真正上线必须用受信任的证书（Let's Encrypt 免费，需要域名）。
"""
import datetime
import ipaddress
import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(BASE_DIR, '_libs'))

try:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
except ImportError:
    print('缺少 cryptography。请先运行：pip install cryptography')
    sys.exit(1)

CERT_DIR = os.path.join(BASE_DIR, 'certs')
CERT_PATH = os.path.join(CERT_DIR, 'server.crt')
KEY_PATH = os.path.join(CERT_DIR, 'server.key')


def main():
    os.makedirs(CERT_DIR, exist_ok=True)

    if os.path.exists(CERT_PATH) and os.path.exists(KEY_PATH):
        print('证书已存在：')
        print('  ' + CERT_PATH)
        print('  ' + KEY_PATH)
        print('如需重新生成，先删掉这两个文件。')
        return

    print('正在生成 2048 位 RSA 密钥...')
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    subject = x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, 'CN'),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, 'Shanlihong Orchard Dev'),
        x509.NameAttribute(NameOID.COMMON_NAME, '127.0.0.1'),
    ])

    now = datetime.datetime.now(datetime.timezone.utc)

    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=825))
        .add_extension(
            x509.SubjectAlternativeName([
                x509.DNSName('localhost'),
                x509.IPAddress(ipaddress.IPv4Address('127.0.0.1')),
            ]),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )

    with open(CERT_PATH, 'wb') as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    with open(KEY_PATH, 'wb') as f:
        f.write(key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        ))

    print('已生成：')
    print('  ' + CERT_PATH)
    print('  ' + KEY_PATH)
    print()
    print('有效期至：%s' % (now + datetime.timedelta(days=825)).strftime('%Y-%m-%d'))


if __name__ == '__main__':
    main()
