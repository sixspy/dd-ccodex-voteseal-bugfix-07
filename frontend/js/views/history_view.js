window.VSHistory = {
  data() { return { rows: [], err: "" }; },
  async mounted(){ await this.load(); },
  methods: {
    async load(){ try{ this.rows = await VSApi.timeline(); this.err=""; } catch(e){ this.err=e.message; } },
    fmt(ts){ return ts ? new Date(ts*1000).toLocaleString() : "-"; },
    isDelegation(r){ return r && (r.action === "delegation.create" || r.action === "delegation.reject" || r.action === "delegation.revoke"); },
    delegationVerdict(r){
      if (!r) return "";
      if (r.action === "delegation.create") return "双边结算";
      if (r.action === "delegation.reject") return "败方留痕";
      return "撤销回源";
    }
  },
  template: `
  <div>
    <div class="msg err" v-if="err">{{ err }}</div>
    <div class="panel">
      <h2>议决时间线</h2>
      <div class="timeline">
        <div class="tl-item" v-for="(r,i) in rows" :key="i">
          <div class="tl-dot"></div>
          <div class="tl-body">
            <div class="t">{{ fmt(r.created_at) }} · {{ r.kind }} · {{ r.actor }}
              <span class="tag" v-if="isDelegation(r)" :class="r.action === 'delegation.reject' ? 'bad' : 'ok'">{{ delegationVerdict(r) }}</span>
            </div>
            <div>{{ r.action }} → {{ r.target }}</div>
            <div>{{ r.detail }}</div>
          </div>
        </div>
      </div>
    </div>
  </div>`
};
