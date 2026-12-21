import { reactive } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { computeAppsAndMenuItems, reorderApps } from "@web/webclient/menus/menu_helpers";

/**
 * Keeps track of whether the full-screen home menu is displayed, and gives
 * access to the (user-ordered) list of apps it shows.
 */
export const homeMenuService = {
    dependencies: ["action", "menu"],
    start(env, { action, menu }) {
        const state = reactive({ isOpen: false });

        function hasAction() {
            return Boolean(action.currentController);
        }

        function setOpen(isOpen) {
            if (state.isOpen === isOpen) {
                return;
            }
            state.isOpen = isOpen;
            document.body.classList.toggle("o_home_menu_open", isOpen);
            env.bus.trigger("HOME_MENU:TOGGLED", { isOpen });
        }

        function readSavedOrder() {
            const config = user.settings?.homemenu_config;
            if (!config) {
                return null;
            }
            if (Array.isArray(config)) {
                return config;
            }
            try {
                const parsed = JSON.parse(config);
                return Array.isArray(parsed) ? parsed : null;
            } catch {
                return null;
            }
        }

        // Any action displayed in the main area hides the home menu
        // (dialog actions, opened "on top", do not).
        env.bus.addEventListener("ACTION_MANAGER:UI-UPDATED", ({ detail: mode }) => {
            if (mode !== "new") {
                setOpen(false);
            }
        });

        return {
            state,
            get isOpen() {
                return state.isOpen;
            },
            get hasAction() {
                return hasAction();
            },
            open() {
                setOpen(true);
            },
            close() {
                // Without an action behind it, there is nothing to go back to.
                if (hasAction()) {
                    setOpen(false);
                }
            },
            toggle() {
                if (state.isOpen) {
                    this.close();
                } else {
                    this.open();
                }
            },
            getApps() {
                const { apps } = computeAppsAndMenuItems(menu.getMenuAsTree("root"));
                const order = readSavedOrder();
                if (order) {
                    reorderApps(apps, order);
                }
                return apps;
            },
            async saveOrder(xmlids) {
                await user.setUserSettings("homemenu_config", JSON.stringify(xmlids));
            },
        };
    },
};

registry.category("services").add("home_menu", homeMenuService);
