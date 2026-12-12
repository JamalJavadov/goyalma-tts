# dmgbuild settings for GöyAlma TTS
import os.path
app = defines["app"]  # noqa: F821
format = "ULMO"
filesystem = "APFS"
size = None
files = [app]
symlinks = {"Applications": "/Applications"}
badge_icon = None
icon = defines["icon"]  # noqa: F821
icon_locations = {os.path.basename(app): (170, 200), "Applications": (490, 200)}
background = defines["bg"]  # noqa: F821
show_status_bar = False
show_tab_view = False
show_toolbar = False
show_pathbar = False
show_sidebar = False
window_rect = ((200, 160), (660, 420))
default_view = "icon-view"
show_icon_preview = False
arrange_by = None
label_pos = "bottom"
text_size = 13
icon_size = 112
