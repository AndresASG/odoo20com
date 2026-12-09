import { Component, onMounted, onWillUnmount, proxy, signal, useListener } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";
import { useSortable } from "@web/core/utils/sortable_owl";
import { url } from "@web/core/utils/urls";

const DEFAULT_BACKGROUND = "/community_home_theme/static/src/img/home_background.svg";

// Only these font stacks can be chosen in the settings (no free text in CSS).
const FONT_STACKS = {
    system: 'system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif',
    segoe: '"Segoe UI", Tahoma, Geneva, Verdana, sans-serif',
    arial: "Arial, Helvetica, sans-serif",
    roboto: 'Roboto, "Helvetica Neue", Arial, sans-serif',
    open_sans: '"Open Sans", Arial, sans-serif',
    lato: "Lato, Arial, sans-serif",
    verdana: "Verdana, Geneva, sans-serif",
    georgia: 'Georgia, "Times New Roman", serif',
};
const COLOR_RE = /^(#[0-9a-f]{3,8}|rgba?\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}\s*(,\s*(0|1|0?\.\d+)\s*)?\))$/i;
const WEIGHTS = ["300", "400", "500", "600", "700"];
// Once closed, the welcome banner stays hidden until the next login.
const WELCOME_KEY = "community_home_theme.welcome_dismissed";

/**
 * Full-screen home menu: a centered grid of app icons.
 */
export class HomeMenu extends Component {
    static template = "community_home_theme.HomeMenu";

    root = signal.ref();
    appsRoot = signal.ref();

    setup() {
        this.homeMenu = useService("home_menu");
        this.menuService = useService("menu");
        this.commandService = useService("command");
        this.state = proxy({
            apps: this.homeMenu.getApps(),
            focusedIndex: null,
            showWelcome: !browser.sessionStorage.getItem(WELCOME_KEY),
        });
        this.isDragging = false;

        useListener(window, "keydown", (ev) => this.onWindowKeydown(ev));

        useSortable({
            ref: this.appsRoot,
            elements: ".o_draggable",
            cursor: "move",
            delay: 300,
            touchDelay: 600,
            onDragStart: () => {
                this.isDragging = true;
            },
            onDragEnd: () => {
                // Let the click event triggered by the drop pass first.
                setTimeout(() => {
                    this.isDragging = false;
                });
            },
            onDrop: (params) => this.onDrop(params),
        });

        onMounted(() => {
            // Caption variables go on <body> so the navbar (systray, back
            // arrow) shown on top of the home menu can use the same color.
            for (const [name, value] of Object.entries(this.captionVariables)) {
                document.body.style.setProperty(name, value);
            }
            this.root()?.focus({ preventScroll: true });
        });
        onWillUnmount(() => {
            for (const name of Object.keys(this.captionVariables)) {
                document.body.style.removeProperty(name);
            }
        });
    }

    get company() {
        return typeof user.activeCompany === "object" ? user.activeCompany : null;
    }

    get backgroundStyle() {
        let src = DEFAULT_BACKGROUND;
        if (this.company?.has_home_background) {
            src = url("/web/image", {
                model: "res.company",
                field: "home_background_image",
                id: this.company.id,
            });
        }
        return `background-image: url('${src}');`;
    }

    /**
     * Validated CSS variables for the app names, from the company settings.
     */
    get captionVariables() {
        const font = this.company?.home_menu_style || {};
        const vars = {};
        if (FONT_STACKS[font.font_family]) {
            vars["--HomeMenu-caption-font-family"] = FONT_STACKS[font.font_family];
        }
        const size = Number(font.font_size);
        if (size >= 10 && size <= 24) {
            vars["--HomeMenu-caption-font-size"] = `${size}px`;
        }
        if (WEIGHTS.includes(String(font.font_weight))) {
            vars["--HomeMenu-caption-font-weight"] = String(font.font_weight);
        }
        if (typeof font.font_color === "string" && COLOR_RE.test(font.font_color)) {
            vars["--HomeMenu-caption-color"] = font.font_color;
        }
        return vars;
    }

    get userName() {
        return user.name || "";
    }

    onCloseWelcome() {
        this.state.showWelcome = false;
        browser.sessionStorage.setItem(WELCOME_KEY, "1");
    }

    getIconClass(icon) {
        return icon && icon.includes("fa-") ? icon : "oi";
    }

    getIconName(icon) {
        return icon && icon.includes("fa-") ? undefined : icon;
    }

    // -------------------------------------------------------------------------
    // Handlers
    // -------------------------------------------------------------------------

    onAppClick(ev, app) {
        ev.preventDefault();
        if (this.isDragging) {
            return;
        }
        this.openApp(app);
    }

    openApp(app) {
        this.menuService.selectMenu(app.id);
    }

    onDrop({ element, previous }) {
        const order = this.state.apps.map((app) => app.xmlid);
        const movedXmlid = element.dataset.menuXmlid;
        order.splice(order.indexOf(movedXmlid), 1);
        const previousXmlid = previous?.dataset.menuXmlid;
        const targetIndex = previousXmlid ? order.indexOf(previousXmlid) + 1 : 0;
        order.splice(targetIndex, 0, movedXmlid);
        this.state.apps = order.map((xmlid) => this.state.apps.find((a) => a.xmlid === xmlid));
        this.state.focusedIndex = null;
        this.homeMenu.saveOrder(order);
    }

    onWindowKeydown(ev) {
        if (this.isDragging || this.isKeyboardBusy(ev)) {
            return;
        }
        const apps = this.state.apps;
        switch (ev.key) {
            case "ArrowLeft":
            case "ArrowRight":
            case "ArrowUp":
            case "ArrowDown":
                ev.preventDefault();
                this.moveFocus(ev.key);
                return;
            case "Enter":
                if (this.state.focusedIndex !== null && apps[this.state.focusedIndex]) {
                    ev.preventDefault();
                    this.openApp(apps[this.state.focusedIndex]);
                }
                return;
            case "Escape":
                ev.preventDefault();
                this.homeMenu.close();
                return;
        }
        if (ev.key.length === 1 && ev.key !== " " && !ev.ctrlKey && !ev.metaKey && !ev.altKey) {
            // Type anywhere to search menus, like the command palette's "/" mode.
            ev.preventDefault();
            this.commandService.openMainPalette({ searchValue: `/${ev.key}` });
        }
    }

    /**
     * Keyboard events belong to something else when a dialog, popover or the
     * command palette is open, or when the user is typing in a field.
     */
    isKeyboardBusy(ev) {
        const target = ev.target;
        if (
            target instanceof HTMLElement &&
            (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName))
        ) {
            return true;
        }
        return Boolean(
            document.querySelector(".modal, .o_command_palette, .o-dropdown--menu, .o_popover")
        );
    }

    moveFocus(key) {
        const count = this.state.apps.length;
        if (!count) {
            return;
        }
        const current = this.state.focusedIndex;
        if (current === null) {
            this.state.focusedIndex = 0;
            return;
        }
        const perRow = this.getAppsPerRow();
        let next = current;
        if (key === "ArrowLeft") {
            next = (current - 1 + count) % count;
        } else if (key === "ArrowRight") {
            next = (current + 1) % count;
        } else if (key === "ArrowUp") {
            next = current - perRow;
            if (next < 0) {
                const column = current % perRow;
                const lastRowStart = Math.floor((count - 1) / perRow) * perRow;
                next = Math.min(lastRowStart + column, count - 1);
            }
        } else if (key === "ArrowDown") {
            next = current + perRow;
            if (next >= count) {
                next = current % perRow;
            }
        }
        this.state.focusedIndex = next;
        const el = this.appsRoot()?.children[next];
        el?.scrollIntoView({ block: "nearest" });
    }

    getAppsPerRow() {
        const items = [...(this.appsRoot()?.children || [])];
        if (!items.length) {
            return 1;
        }
        const top = items[0].offsetTop;
        const perRow = items.filter((el) => el.offsetTop === top).length;
        return Math.max(perRow, 1);
    }
}
