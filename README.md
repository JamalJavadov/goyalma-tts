# GöyAlma TTS

Azərbaycan dilində mətni **öz kompüterinizdə, internetsiz** səsləndirən pulsuz proqram. macOS (Apple Silicon) və
Windows 10/11 (64-bit) üçün. Hazırlayan: [GöyAlma](https://itsgoyalma.com).

**Yükləmə:** [itsgoyalma.com](https://itsgoyalma.com) və ya bu repozitoriyanın [Releases](../../releases) bölməsi.

## Niyə açıq mənbə?

Proqramın bütün kodu buradadır, istənilən şəxs onu oxuya və özü qura bilər. Mətniniz və səsiniz heç yerə
göndərilmir: interfeys yalnız kompüterin daxilində (`127.0.0.1`) işləyən yerli serverlə danışır. Proqram internetə
yalnız üç halda çıxır:

1. ilk açılışda səs modelini Hugging Face-dən və Python kitabxanalarını PyPI / pytorch.org-dan yükləyəndə
   (model faylları SHA-256 ilə yoxlanılır);
2. yeni versiyanın olub-olmadığını `itsgoyalma.com/downloads/goyalma-tts/latest.json` faylından yoxlayanda;
3. siz «itsgoyalma.com» düyməsini basanda.

### Quraşdırma zamanı təhlükəsizlik xəbərdarlığı

Proqram Apple və Microsoft-un pullu rəsmi tərtibatçı sertifikatı ilə imzalanmayıb, ona görə sistem ilk dəfə xəbərdarlıq
göstərir. Antivirusu söndürməyə ehtiyac yoxdur:

- **Windows:** «Windows protected your PC» pəncərəsində **More info → Run anyway**.
- **macOS:** proqramı Applications-a köçürün, bir dəfə açmağa çalışın, sonra
  **System Settings → Privacy & Security → Open Anyway**.

## Necə işləyir

| Qovluq | Nədir |
| --- | --- |
| `app/` | Ortaq nüvə: yerli server (`server.py`), ilk quraşdırma (`setup_runtime.py`), səs mühərriki (`engine_worker.py`), mətn hazırlığı (`textplan.py`), audio emalı (`audio_post.py`), interfeys (`ui/`) |
| `mac/` | macOS pəncərəsi (Swift + WKWebView) |
| `windows/` | Windows quraşdırıcısı (NSIS); interfeys Microsoft Edge-in tətbiq pəncərəsində açılır |
| `build/` | `build_mac.sh` (DMG) və `build_windows.sh` (Setup.exe) |

İlk açılışda proqram Python mühitini, PyTorch-u, OmniVoice kitabxanasını və Azərbaycan səs modelini
(`LocalDoc/omnivoice-azerbaijani`, ≈3.3 GB) istifadəçinin öz qovluğuna yükləyir. Sonra kompüterin sürətini ölçür və üç
rejimdən (Yüksək keyfiyyət, Normal, Sürətli) ən uyğununu seçir.

## Qurmaq

macOS-da (Apple Silicon), Xcode Command Line Tools, Homebrew `makensis` və `vendor/README.md`-dəki fayllarla:

```bash
python3 -m venv .build-venv && .build-venv/bin/pip install dmgbuild pillow
zsh build/build_mac.sh
zsh build/build_windows.sh
```

Nəticə `dist/` qovluğuna yazılır.

## Lisenziyalar

- Bu repozitoriyadakı kod: [MIT](LICENSE).
- Səs modeli [LocalDoc/omnivoice-azerbaijani](https://huggingface.co/LocalDoc/omnivoice-azerbaijani): CC BY-NC 4.0, yalnız
  qeyri-kommersiya istifadəsi. Əsas model OmniVoice (k2-fsa): Apache 2.0. Audio kodek: Higgs Audio v2 Tokenizer.
