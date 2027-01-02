#!/usr/bin/env python3
"""Recall of memfacts.redact() on a hand-written corpus of made-up secrets and harmless near-misses."""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO), str(REPO / "demo")]

from make_session import FAKE_TOKEN

from memfacts import redact

# (label, text as it could appear in a tool call, the part that must not survive)
SECRETS = [
    ("GitHub token in export", f"export GH={FAKE_TOKEN}", FAKE_TOKEN),
    ("Stripe live key", "charge with sk_live_FAKE0000111122223333", "FAKE0000111122223333"),
    ("Hugging Face token", "hf login hf_FAKE000011112222333344445555", "FAKE000011112222"),
    ("env password", "DB_PASSWORD=plum-orchid-77 ./start", "plum-orchid-77"),
    ("JSON api key", '{"apiKey": "q8w7e6r5t4y3"}', "q8w7e6r5t4y3"),
    ("YAML password", "password: correcthorse9", "correcthorse9"),
    ("long flag", "tool --secret zz91kkq02 --force", "zz91kkq02"),
    ("URL credentials", "redis://app:r3dispass@cache:6379/0", "r3dispass"),
    ("curl basic auth", "curl -u bob:s3same-open https://x.example", "s3same-open"),
    ("mysql -p", "mysql -u root -pTiger8899 shop", "Tiger8899"),
    ("sshpass", "sshpass -p Lemon4455 ssh box", "Lemon4455"),
    ("cookie header", "curl -H 'Cookie: sid=9f8e7d6c5b4a' https://x.example", "9f8e7d6c5b4a"),
    ("password in a sentence", "the admin password is Walnut2211", "Walnut2211"),
    ("psql connection string", 'psql "host=db user=app pwd=Maple6633"', "Maple6633"),
    ("docker login -p", "docker login -u bob -p Cedar7788", "Cedar7788"),
    ("echo into chpasswd", "echo 'root:Birch1010' | chpasswd", "Birch1010"),
    ("key with no name", "use 7f3a9c1e5b8d2046a1c3e5f7092b4d6e for the call", "7f3a9c1e5b8d2046"),
]

# harmless text that looks close to a secret and should be stored unchanged
NEAR_MISSES = [
    "git clone https://example.com/repo.git --depth 1",
    "mysql -u root -P 3306 shop",
    "grep -n password README.md",
    "the token bucket refills every second",
    "git show 95f00acf6158e6e17a565e2b2222298ca07a4ecb",
    "mkdir -p build/output",
    "ssh-keygen -t ed25519 -f deploy_key",
    "max_tokens=4096",
    "python3 tokenizer.py --input notes.txt",
    "secret_santa.py --list names.txt",
]


def main():
    missed = [label for label, text, secret in SECRETS if secret in redact(text)]
    changed = [text for text in NEAR_MISSES if redact(text) != text]
    hit = len(SECRETS) - len(missed)
    print(f"recall: {hit} of {len(SECRETS)} fake secrets redacted ({100 * hit / len(SECRETS):.0f}%)")
    print(f"false positives: {len(changed)} of {len(NEAR_MISSES)} near-misses changed")
    for label in missed:
        print(f"missed: {label}")
    for text in changed:
        print(f"changed: {text}")


if __name__ == "__main__":
    main()
