import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile, writeFile, mkdtemp, rm} from 'node:fs/promises';
import {spawnSync} from 'node:child_process';
import path from 'node:path';
import os from 'node:os';

test('cell projections publish atomically after private records and failures only warn', async t => {
  const source = await readFile(new URL('../templates/FirRun.java', import.meta.url), 'utf8');
  for (const [original, shared] of [['mesh-summary.json','mesh-cells.json'], ['complete.json','complete-cells.json']]) {
    const written = source.indexOf(`atomicText(output.resolve("${original}")`);
    assert.ok(written > 0);
    assert.ok(source.indexOf(`MeshCells.publish(output,"${shared}"`) > written);
  }
  const root = await mkdtemp(path.join(os.tmpdir(), 'mesh-cells-'));
  t.after(() => rm(root, {recursive:true, force:true}));
  await writeFile(path.join(root, 'MeshCells.java'), source.slice(source.indexOf('final class MeshCells {')));
  await writeFile(path.join(root, 'Harness.java'), `
import java.nio.file.*;
import java.util.*;
public class Harness {
  public static void main(String[] args) throws Exception {
    Path root=Paths.get(args[0]); List<String> warnings=new ArrayList<>();
    String sha="a".repeat(64);
    for(String name:List.of("mesh-cells.json","complete-cells.json")) {
      Path ok=Files.createDirectory(root.resolve(name+"-ok")); Files.createDirectory(ok.resolve("monitoring"));
      MeshCells.publish(ok,name,"12345",254574767,sha,warnings::add);
      if(!warnings.isEmpty()||Files.exists(ok.resolve("monitoring/"+name+".tmp")))throw new AssertionError("Incomplete publication");
      MeshCells.publish(ok,name,"12345",254574767,sha,warnings::add);
      if(!warnings.isEmpty())throw new AssertionError("Replacement failed");
      for(String failure:List.of("missing-monitoring","existing-temporary","rename-failure")) {
        Path p=Files.createDirectory(root.resolve(name+"-"+failure));
        if(!failure.equals("missing-monitoring"))Files.createDirectory(p.resolve("monitoring"));
        if(failure.equals("existing-temporary"))Files.write(p.resolve("monitoring/"+name+".tmp"),new byte[]{1,2,3});
        if(failure.equals("rename-failure"))Files.createDirectory(p.resolve("monitoring/"+name));
        MeshCells.publish(p,name,"12345",254574767,sha,warnings::add);
        if(!warnings.equals(List.of("FIR_MESH_CELLS_UNAVAILABLE: monitoring-copy-failed")))throw new AssertionError("Expected categorical warning");
        warnings.clear();
        if(failure.equals("existing-temporary")&&!Arrays.equals(Files.readAllBytes(p.resolve("monitoring/"+name+".tmp")),new byte[]{1,2,3}))throw new AssertionError("Stale file touched");
        if(failure.equals("rename-failure")&&Files.exists(p.resolve("monitoring/"+name+".tmp")))throw new AssertionError("Temporary retained");
      }
    }
  }
}`);
  for (const [command, args] of [['javac',['MeshCells.java','Harness.java']], ['java',['-cp',root,'Harness',root]]]) {
    const result=spawnSync(command,args,{cwd:root,encoding:'utf8',windowsHide:true,timeout:30000});
    assert.equal(result.status,0,result.stderr || String(result.error));
  }
  for (const name of ['mesh-cells.json','complete-cells.json']) {
    const bytes=await readFile(path.join(root,`${name}-ok`,'monitoring',name));
    assert.deepEqual(JSON.parse(bytes),{job_id:'12345',cells:254574767,input_sha256:'a'.repeat(64),state:'completed'});
  }
});
