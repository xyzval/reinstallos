# Bundled installer assets

## Cygwin setup 2.941 (x86-64)

- File: `cygwin-setup-2.941-x86_64.exe`
- Official source: `https://cygwin.com/setup-x86_64.exe`
- Size: `1604240` bytes
- SHA-256: `9d31ffc08b14eaaf5ddf15799a934f6bc1be3d87ed986736cb1980c508ed9502`
- SHA-512: `9bbbd4de497842446af58af875590ace5d8fa3c557cd7e27328569dfa68e58213da1cc1a6fb7102d4f0f01be38e0b92c6fa74f61b6eb7351a0481ca4bd9e8781`
- Official signing-key fingerprint: `5640 5CF6 FCC8 1574 682A 5D56 1A69 8DE9 E2E5 6300`

The detached signature downloaded from `https://cygwin.com/setup-x86_64.exe.sig`
was verified with GnuPG against the official key from
`https://cygwin.com/key/pubring.asc`. The SHA-512 value also matched the official
`https://cygwin.com/sha512.sum` entry. The bot verifies the exact byte count,
PE `MZ` header, and pinned SHA-256 before every Windows-source reinstall.

This asset is bundled because the Cygwin origin can return HTTP 403 to data-center
IP addresses. A source Windows VPS must not enter an uncertain reinstall state
because an external bootstrap download was blocked.
