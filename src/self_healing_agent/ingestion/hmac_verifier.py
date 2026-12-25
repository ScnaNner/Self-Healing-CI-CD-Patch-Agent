import hmac


def verify(secret, raw, signature):
    expected = "sha256=" + hmac.digest(secret.encode(), raw, "sha256").hex()
    return (
        bool(secret)
        and signature.isascii()
        and hmac.compare_digest(signature, expected)
    )
