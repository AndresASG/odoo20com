import { useBus, useService } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { render } from "@web/owl2/utils";
import { WebClient } from "@web/webclient/webclient";
import { HomeMenu } from "../home_menu/home_menu";

patch(WebClient, {
    components: {
        ...WebClient.components,
        HomeMenu,
    },
});

patch(WebClient.prototype, {
    setup() {
        super.setup();
        this.homeMenu = useService("home_menu");
        useBus(this.env.bus, "HOME_MENU:TOGGLED", () => render(this));
    },

    /**
     * Without an action in the URL (e.g. right after login, or on /odoo),
     * show the home menu instead of opening the first app.
     */
    _loadDefaultApp() {
        const isScopedApp = this.env.services.pwa?.isScopedApp;
        if (!isScopedApp && this.menuService.getApps().length) {
            this.homeMenu.open();
            return;
        }
        return super._loadDefaultApp(...arguments);
    },
});
