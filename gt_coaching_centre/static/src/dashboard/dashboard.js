import { Component, onMounted, proxy, useProps } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

export class CoachingDashboard extends Component {
    static template = "gt_coaching_centre.Dashboard";
    props = useProps({ ...standardActionServiceProps });

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = proxy({ data: null, loading: true, error: false, filters: {} });
        onMounted(() => this.load(this.props.state?.filters || {}));
    }

    async load(filters) {
        this.state.loading = true;
        this.state.error = false;
        try {
            const data = await this.orm.call("coaching.dashboard", "snapshot", [{ ...filters }]);
            this.state.data = data;
            this.state.filters = { ...data.filters };
            this.props.updateActionState?.({ filters: { ...data.filters } });
        } catch (error) {
            this.state.error = error.data?.name === "odoo.exceptions.ValidationError"
                ? error.data.message
                : "Unable to load the dashboard. Check your connection and access, then retry.";
        } finally {
            this.state.loading = false;
        }
    }

    change(key, raw) {
        const next = { ...this.state.filters, [key]: Number(raw) || false };
        if (key === "company") {
            return this.load({ company: next.company });
        }
        if (key === "course") {
            next.batch = false;
        }
        if (key === "session") {
            delete next.start;
            delete next.end;
        }
        return this.load(next);
    }

    open(action) {
        return this.action.doAction(JSON.parse(JSON.stringify(action)));
    }

    money(item) {
        return item.value.toLocaleString(undefined, {
            minimumFractionDigits: item.digits, maximumFractionDigits: item.digits,
        });
    }

    month(key) {
        const [year, month] = key.split("-").map(Number);
        return new Date(year, month - 1).toLocaleDateString(undefined, { month: "short", year: "2-digit" });
    }
}

registry.category("actions").add("gt_coaching_centre.dashboard", CoachingDashboard);
