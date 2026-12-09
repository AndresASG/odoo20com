{
    "name": "Community Home Menu Theme",
    "summary": "Free full-screen app icon home screen for Odoo Community: no side bar, your own background and fonts",
    "description": """
Turns the Odoo Community backend into a home-screen based interface:

* Full-screen home screen with app icons in a centered grid
* Inside an app: app icon and name in the navbar, no side bar
* Hover the app icon to return to the home screen; arrow to go back to the app
* Drag and drop to reorder apps (saved per user)
* Keyboard navigation and type-to-search
* Light navbar, background image and app name font, size, weight and color per company
    """,
    "version": "20.0.1.2.0",
    "category": "Themes/Backend",
    "license": "LGPL-3",
    "author": "ERP2XL",
    "website": "https://erp2xl.com/modules/",
    "depends": [
        "web",
        "base_setup",
    ],
    "excludes": [
        "web_enterprise",
    ],
    "data": [
        "views/res_config_settings_views.xml",
    ],
    "assets": {
        "web._assets_primary_variables": [
            (
                "after",
                "web/static/src/scss/primary_variables.scss",
                "community_home_theme/static/src/scss/primary_variables.scss",
            ),
        ],
        "web.assets_backend": [
            "community_home_theme/static/src/home_menu/home_menu_service.js",
            "community_home_theme/static/src/home_menu/home_menu.js",
            "community_home_theme/static/src/home_menu/home_menu.xml",
            "community_home_theme/static/src/home_menu/home_menu.scss",
            "community_home_theme/static/src/navbar/navbar.js",
            "community_home_theme/static/src/navbar/navbar.xml",
            "community_home_theme/static/src/navbar/navbar.scss",
            "community_home_theme/static/src/webclient/webclient.js",
            "community_home_theme/static/src/webclient/webclient.xml",
        ],
    },
    "images": [
        "static/description/banner.png",
        "static/description/screenshot_home_midnight.png",
    ],
    "installable": True,
    "application": False,
    "auto_install": False,
}
