import { browser } from "@web/core/browser/browser";
import { useBus, useService } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { NavBar } from "@web/webclient/navbar/navbar";

patch(NavBar.prototype, {
    setup() {
        super.setup();
        this.homeMenu = useService("home_menu");
        useBus(this.env.bus, "HOME_MENU:TOGGLED", () => {
            this.render();
            // App sections were hidden while the home menu was open: measure
            // them again once they are visible.
            browser.requestAnimationFrame(() => this.adapt());
        });
    },

    get currentAppIcon() {
        const app = this.currentApp;
        if (!app) {
            return null;
        }
        if (app.webIconData) {
            return { src: app.webIconData };
        }
        if (app.webIconClass) {
            const isFontAwesome = app.webIconClass.includes("fa-");
            return {
                iconClass: isFontAwesome ? app.webIconClass : "oi",
                iconName: isFontAwesome ? undefined : app.webIconClass,
                color: app.webIconColor,
                background: app.webIconBg,
            };
        }
        return null;
    },

    onHomeToggleClick() {
        this.homeMenu.toggle();
    },

    onAllAppsBtnClick() {
        // Small screens: "All Apps" in the burger menu opens the home menu.
        this._closeAppMenuSidebar();
        this.homeMenu.open();
    },
});
