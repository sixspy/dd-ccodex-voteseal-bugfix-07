window.VSPower = {
  data() {
    return {
      delegates: [], delegations: [], settlement: null, err: "", msg: "",
      dlg: { code: "", from_address: "", to_address: "", amount: 10, note: "" },
      dep: { address: "", display_name: "", voting_power: 100, note: "" }
    };
  },
  computed: {
    activeTotal() {
      return this.delegates.filter(d => d.status === "active")
        .reduce((s, d) => s + Number(d.voting_power), 0);
    },
    gapRows() {
      return (this.settlement && this.settlement.items || []).filter(x => x.dst_gap > 0 || !x.settled);
    }
  },
  async mounted(){ await this.load(); },
  methods: {
    async load(){
      try {
        this.delegates = await VSApi.delegates();
        this.delegations = await VSApi.delegations();
        this.settlement = await VSApi.delegationSettlement();
        this.err="";
      } catch(e){ this.err=e.message; }
    },
    async saveDelegate(){ try{ await VSApi.upsertDelegate(this.dep); await this.load(); } catch(e){ this.err=e.message; } },
    async createDlg(){
      try{
        const r = await VSApi.createDelegation(this.dlg);
        this.msg = `委托 ${r.code} 双边结算：源 ${r.src_before}→${r.src_after}，目标 ${r.dst_before}→${r.dst_after}，目标差额 ${r.target_gap}`;
        this.err = "";
        await this.load();
      } catch(e){
        // 缺目标加计整笔回滚：源算力零动、委托正式零增
        this.err = e.message;
        this.msg = "";
      }
    },
    async revoke(code){ try{ await VSApi.revokeDelegation(code); await this.load(); } catch(e){ this.err=e.message; } },
  },
  template: `
  <div>
    <div class="msg err" v-if="err">{{ err }}</div>
    <div class="msg ok" v-if="msg">{{ msg }}</div>
    <div class="panel">
      <h2>登记 / 更新委托人</h2>
      <div class="form-row">
        <div class="field"><label>地址</label><input v-model="dep.address" /></div>
        <div class="field"><label>显示名</label><input v-model="dep.display_name" /></div>
        <div class="field"><label>算力</label><input type="number" v-model.number="dep.voting_power" /></div>
      </div>
      <button class="btn" @click="saveDelegate">保存</button>
    </div>
    <div class="panel">
      <h2>委托算力 <span class="tag" :class="gapRows.length ? 'bad' : 'ok'">{{ gapRows.length ? '目标差额 ' + gapRows.length : '双边一致' }}</span></h2>
      <p class="msg">在册活跃算力合计 {{ activeTotal }} · 目标差额合计 {{ settlement ? settlement.items.reduce((s,x)=>s+Number(x.dst_gap),0) : 0 }}</p>
      <div class="table-wrap">
        <table>
          <thead><tr><th>地址</th><th>名称</th><th>算力</th><th>状态</th></tr></thead>
          <tbody>
            <tr v-for="d in delegates" :key="d.id">
              <td>{{ d.address }}</td><td>{{ d.display_name }}</td><td>{{ d.voting_power }}</td>
              <td><span class="tag" :class="d.status==='active'?'ok':'warn'">{{ d.status }}</span></td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
    <div class="panel">
      <h2>发起委托</h2>
      <div class="form-row">
        <div class="field"><label>单号</label><input v-model="dlg.code" /></div>
        <div class="field"><label>从</label><input v-model="dlg.from_address" /></div>
        <div class="field"><label>到</label><input v-model="dlg.to_address" /></div>
        <div class="field"><label>数量</label><input type="number" v-model.number="dlg.amount" /></div>
      </div>
      <button class="btn" @click="createDlg">委托</button>
      <h2 style="margin-top:1rem">委托记录（双边复核）</h2>
      <div class="table-wrap">
        <table>
          <thead><tr><th>单号</th><th>从</th><th>到</th><th>数量</th><th>目标差额</th><th>复核</th><th>状态</th><th></th></tr></thead>
          <tbody>
            <tr v-for="r in (settlement ? settlement.items : [])" :key="r.code">
              <td>{{ r.code }}</td><td>{{ r.from_address }}</td><td>{{ r.to_address }}</td><td>{{ r.amount }}</td>
              <td>{{ r.dst_gap }}</td>
              <td><span class="tag" :class="r.settled ? 'ok' : 'bad'">{{ r.settled ? '双边已结算' : '单边未加目标' }}</span></td>
              <td>{{ r.status }}</td>
              <td><button class="btn ghost" v-if="r.status==='active'" @click="revoke(r.code)">撤销</button></td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>`
};
