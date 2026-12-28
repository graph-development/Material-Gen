"""The one place for web addresses."""

HELP_URL = "https://github.com/graph-development/blender-addon-updates/issues"


def help_button(layout, **look):
    layout.operator("wm.url_open", **{"text": "Report a Bug / Get Help", "icon": 'URL', **look}).url = HELP_URL


GUIDE_URL = "https://github.com/graph-development/Material-Gen/blob/main/docs/Material%20Gen%20User%20Guide.pdf"


def guide_button(layout, **look):
    layout.operator("wm.url_open", **{"text": "User Guide", "icon": 'HELP', **look}).url = GUIDE_URL
