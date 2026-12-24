"""The one place for web addresses."""

HELP_URL = "https://github.com/graph-development/blender-addon-updates/issues"


def help_button(layout, **look):
    layout.operator("wm.url_open", **{"text": "Report a Bug / Get Help", "icon": 'URL', **look}).url = HELP_URL
