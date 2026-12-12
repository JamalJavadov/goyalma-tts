"""Creates an Azerbaijani NSIS language (Azerbaijani.nlf + Azerbaijani.nsh) from NSIS's English files.

NSIS ships no Azerbaijani translation; this translates every string the GöyAlma TTS installer and
uninstaller can show. Strings that never appear keep their English text.
Usage: python3 make_nsis_lang.py <nsis share dir> <out dir>
"""
import re
import sys
from pathlib import Path

NLF = {
    "SetupCaption": "$(^Name) quraşdırılması",
    "UninstallCaption": "$(^Name) silinməsi",
    "LicenseSubCaption": ": Məlumat",
    "DirSubCaption": ": Quraşdırma qovluğu",
    "InstallingSubCaption": ": Quraşdırılır",
    "CompletedSubCaption": ": Tamamlandı",
    "ConfirmSubCaption": ": Təsdiq",
    "UninstallingSubCaption": ": Silinir",
    "UnCompletedSubCaption": ": Tamamlandı",
    "BackBtn": "< &Geri",
    "NextBtn": "&İrəli >",
    "AgreeBtn": "&Razıyam",
    "AcceptBtn": "Şərtləri &qəbul edirəm",
    "DontAcceptBtn": "Şərtləri qəbul &etmirəm",
    "InstallBtn": "&Quraşdır",
    "UninstallBtn": "&Sil",
    "CancelBtn": "Ləğv et",
    "CloseBtn": "&Bağla",
    "BrowseBtn": "&Seç...",
    "ShowDetailsBtn": "&Ətraflı",
    "ClickNext": "Davam etmək üçün «İrəli» düyməsini sıxın.",
    "ClickInstall": "Quraşdırmanı başlatmaq üçün «Quraşdır» düyməsini sıxın.",
    "ClickUninstall": "Silməni başlatmaq üçün «Sil» düyməsini sıxın.",
    "Name": "Ad",
    "Completed": "Tamamlandı",
    "LicenseText": "Quraşdırmadan əvvəl məlumatı oxuyun. Razısınızsa, «Razıyam» düyməsini sıxın.",
    "DirText": "$(^NameDA) aşağıdakı qovluğa quraşdırılacaq. Başqa qovluq seçmək üçün «Seç» düyməsini sıxın. $_CLICK",
    "DirSubText": "Quraşdırma qovluğu",
    "DirBrowseText": "$(^NameDA) üçün qovluq seçin:",
    "SpaceAvailable": '"Boş yer: "',
    "SpaceRequired": '"Lazım olan yer: "',
    "UninstallingText": "$(^NameDA) aşağıdakı qovluqdan silinəcək. $_CLICK",
    "UninstallingSubText": "Silinən qovluq:",
    "FileError": "Fayl yazıla bilmədi: \\r\\n\\r\\n$0\\r\\n\\r\\nDayandırmaq üçün «Abort», təkrar cəhd üçün «Retry»,\\r\\nkeçmək üçün «Ignore» sıxın.",
    "FileError_NoIgnore": "Fayl yazıla bilmədi: \\r\\n\\r\\n$0\\r\\n\\r\\nTəkrar cəhd üçün «Retry», dayandırmaq üçün «Cancel» sıxın.\\r\\n(GöyAlma TTS açıqdırsa, əvvəlcə onu bağlayın.)",
    "CantWrite": '"Yazıla bilmədi: "',
    "CopyFailed": "Köçürmə alınmadı",
    "CopyTo": '"Köçürülür: "',
    "CreateFolder": '"Qovluq yaradılır: "',
    "CreateShortcut": '"Qısayol yaradılır: "',
    "CreatedUninstaller": '"Silmə proqramı yaradıldı: "',
    "Delete": '"Fayl silinir: "',
    "DeleteOnReboot": '"Yenidən başladanda silinəcək: "',
    "ErrorCreatingShortcut": '"Qısayol yaradıla bilmədi: "',
    "ErrorCreating": '"Yaradıla bilmədi: "',
    "ErrorDecompressing": "Məlumat açıla bilmədi! Quraşdırma faylı zədələnib? Yenidən yükləyin.",
    "Exec": '"İcra: "',
    "Extract": '"Açılır: "',
    "ErrorWriting": '"Açılır: fayla yazıla bilmədi "',
    "InvalidOpcode": "Quraşdırma faylı zədələnib. Yenidən yükləyin.",
    "OutputFolder": '"Qovluq: "',
    "RemoveFolder": '"Qovluq silinir: "',
    "Skipped": '"Keçildi: "',
    "CopyDetails": "Ətraflı məlumatı kopyala",
    "LogInstall": "Quraşdırma jurnalını yaz",
}

NSH = {
    "MUI_TEXT_WELCOME_INFO_TITLE": "$(^NameDA) quraşdırmasına xoş gəlmisiniz",
    "MUI_TEXT_WELCOME_INFO_TEXT": "Bu proqram $(^NameDA)-i kompüterinizə quraşdıracaq.$\\r$\\n$\\r$\\n$_CLICK",
    "MUI_UNTEXT_WELCOME_INFO_TITLE": "$(^NameDA) silinməsi",
    "MUI_UNTEXT_WELCOME_INFO_TEXT": "$(^NameDA) kompüterinizdən silinəcək.$\\r$\\n$\\r$\\nBaşlamazdan əvvəl $(^NameDA)-i bağlayın.$\\r$\\n$\\r$\\n$_CLICK",
    "MUI_TEXT_LICENSE_TITLE": "Vacib məlumat",
    "MUI_TEXT_LICENSE_SUBTITLE": "Quraşdırmadan əvvəl oxuyun.",
    "MUI_INNERTEXT_LICENSE_BOTTOM": "Razısınızsa, davam etmək üçün «Razıyam» düyməsini sıxın.",
    "MUI_INNERTEXT_LICENSE_BOTTOM_CHECKBOX": "Razısınızsa, aşağıdakı qutunu işarələyin. $_CLICK",
    "MUI_INNERTEXT_LICENSE_BOTTOM_RADIOBUTTONS": "Razısınızsa, aşağıda birinci variantı seçin. $_CLICK",
    "MUI_INNERTEXT_LICENSE_TOP": "Qalan hissəni görmək üçün aşağı sürüşdürün.",
    "MUI_TEXT_DIRECTORY_TITLE": "Quraşdırma yerini seçin",
    "MUI_TEXT_DIRECTORY_SUBTITLE": "$(^NameDA)-in quraşdırılacağı qovluğu seçin.",
    "MUI_TEXT_INSTALLING_TITLE": "Quraşdırılır",
    "MUI_TEXT_INSTALLING_SUBTITLE": "$(^NameDA) quraşdırılır, bir az gözləyin.",
    "MUI_TEXT_FINISH_TITLE": "Quraşdırma tamamlandı",
    "MUI_TEXT_FINISH_SUBTITLE": "Quraşdırma uğurla başa çatdı.",
    "MUI_TEXT_ABORT_TITLE": "Quraşdırma dayandırıldı",
    "MUI_TEXT_ABORT_SUBTITLE": "Quraşdırma tamamlanmadı.",
    "MUI_UNTEXT_UNINSTALLING_TITLE": "Silinir",
    "MUI_UNTEXT_UNINSTALLING_SUBTITLE": "$(^NameDA) silinir, bir az gözləyin.",
    "MUI_UNTEXT_FINISH_TITLE": "Silmə tamamlandı",
    "MUI_UNTEXT_FINISH_SUBTITLE": "$(^NameDA) uğurla silindi.",
    "MUI_UNTEXT_ABORT_TITLE": "Silmə dayandırıldı",
    "MUI_UNTEXT_ABORT_SUBTITLE": "Silmə tamamlanmadı.",
    "MUI_TEXT_FINISH_INFO_TITLE": "$(^NameDA) hazırdır",
    "MUI_TEXT_FINISH_INFO_TEXT": "$(^NameDA) kompüterinizə quraşdırıldı.$\\r$\\n$\\r$\\nBağlamaq üçün «Bitir» düyməsini sıxın.",
    "MUI_TEXT_FINISH_INFO_REBOOT": "Quraşdırmanı tamamlamaq üçün kompüter yenidən başladılmalıdır. İndi başladılsın?",
    "MUI_UNTEXT_FINISH_INFO_TITLE": "$(^NameDA) silindi",
    "MUI_UNTEXT_FINISH_INFO_TEXT": "$(^NameDA) kompüterinizdən silindi.$\\r$\\n$\\r$\\nBağlamaq üçün «Bitir» düyməsini sıxın.",
    "MUI_TEXT_FINISH_REBOOTNOW": "İndi yenidən başlat",
    "MUI_TEXT_FINISH_REBOOTLATER": "Sonra özüm başladacağam",
    "MUI_TEXT_FINISH_RUN": "$(^NameDA)-i &indi aç",
    "MUI_TEXT_FINISH_SHOWREADME": "&Oxu faylını göstər",
    "MUI_BUTTONTEXT_FINISH": "&Bitir",
    "MUI_UNTEXT_CONFIRM_TITLE": "$(^NameDA)-i sil",
    "MUI_UNTEXT_CONFIRM_SUBTITLE": "$(^NameDA) kompüterinizdən silinəcək.",
    "MUI_TEXT_ABORTWARNING": "$(^Name) quraşdırmasından çıxmaq istəyirsiniz?",
    "MUI_UNTEXT_ABORTWARNING": "$(^Name) silinməsindən çıxmaq istəyirsiniz?",
}


def main():
    share, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    src = (share / "Contrib" / "Language files" / "English.nlf").read_text(encoding="utf-8-sig").splitlines()
    lines, key = [], None
    for i, line in enumerate(src):
        if line.strip() == "1033":
            line = "1068"
        if key and key in NLF:
            line = NLF[key]
        key = line[3:].strip() if line.startswith("# ^") else None
        lines.append(line)
    (out / "Azerbaijani.nlf").write_text("﻿" + "\n".join(lines) + "\n", encoding="utf-8")

    nsh = (share / "Contrib" / "Language files" / "English.nsh").read_text(encoding="utf-8-sig")
    nsh = nsh.replace('!insertmacro LANGFILE "English" "English" "English" "English"',
                      '!insertmacro LANGFILE "Azerbaijani" "Azerbaijani" "Azərbaycanca" "Azerbaycanca"')
    for k, v in NSH.items():
        nsh, n = re.subn(r'(\$\{LangFileString\} ' + k + r' )"[^"\n]*"', lambda m: m.group(1) + '"' + v + '"', nsh)
        assert n >= 1, k
    (out / "Azerbaijani.nsh").write_text("﻿" + nsh, encoding="utf-8")


if __name__ == "__main__":
    main()
