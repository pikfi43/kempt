import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node for a DOM stub")
def test_finished_cleanup_releases_rows_but_preview_keeps_them():
    app = Path(__file__).resolve().parents[2] / "src/kempt/gui/frontend/static/js/app.js"
    script = r'''
const fs = require("node:fs"), vm = require("node:vm");
const stub = () => ({rows: [], append(x){ this.rows.push(x); }, replaceChildren(){ this.rows = []; },
                    addEventListener(){}, remove(){}, classList:{ add(){}, remove(){} }});
const elements = {};
const context = vm.createContext({
  document:{createElement: stub, getElementById: id => elements[id] ??= stub(), querySelectorAll: () => []},
  window:stub(), setTimeout(){}, console
});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
vm.runInContext('state.bridge = {personal_get(){}}', context);
for (const action of ["preview", "cleanup"]) {
    vm.runInContext("state.action = '" + action + "';", context);
    elements.plan?.replaceChildren();
    for (let i = 0; i < 5000; i++)
        context.onEvent(JSON.stringify({type:"decision",file:"x",destination:"a/x"}));
    if (elements.plan.rows.length !== 5000) throw Error("before");
    context.onFinished(0);
    console.log(action, elements.plan.rows.length);
}
'''
    proc = subprocess.run(["node", "-e", script, str(app)], text=True, capture_output=True, timeout=20)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines() == ["preview 5000", "cleanup 0"]
