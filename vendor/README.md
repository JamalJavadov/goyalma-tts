# Third-party files needed for a build (not stored in git)

| File | Source |
| --- | --- |
| `cpython-3.12.16+20261211-aarch64-apple-darwin-install_only.tar.gz` | https://github.com/astral-sh/python-build-standalone/releases/tag/20261211 |
| `cpython-3.12.16+20261211-x86_64-pc-windows-msvc-install_only.tar.gz` | https://github.com/astral-sh/python-build-standalone/releases/tag/20261211 |
| `vcredist/vc_redist.x64.exe` | https://aka.ms/vs/17/release/vc_redist.x64.exe (Microsoft Visual C++ 2015–2022 x64) |

Check the Python archives against `SHA256SUMS` (published with that release). The Windows build script checks the
`vc_redist.x64.exe` SHA-256 itself.
