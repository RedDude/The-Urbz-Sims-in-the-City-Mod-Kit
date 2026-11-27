import ghidra.app.script.GhidraScript;
import ghidra.app.decompiler.*;
import ghidra.program.model.listing.*;
import ghidra.program.model.address.*;
import ghidra.program.model.lang.*;
import java.io.*; import java.math.BigInteger; import java.nio.file.*;
public class DecompFromMap extends GhidraScript {
  public void run() throws Exception {
    String dir = getScriptArgs()[0];
    Register tm = currentProgram.getRegister("TMode");
    for (String line : Files.readAllLines(Paths.get(dir, "funcs.txt"))) {
      String[] p = line.trim().split(" "); Address a = toAddr(Long.parseLong(p[0], 16));
      try { if (tm != null && p[1].equals("1")) currentProgram.getProgramContext().setValue(tm, a, a, BigInteger.ONE); } catch (Exception e) {}
      disassemble(a);
      if (getFunctionAt(a) == null) createFunction(a, null);
    }
    DecompInterface di = new DecompInterface(); di.openProgram(currentProgram);
    PrintWriter pw = new PrintWriter(new FileWriter(dir + "/all.c"));
    for (Function f : currentProgram.getFunctionManager().getFunctions(true)) {
      DecompileResults r = di.decompileFunction(f, 60, monitor);
      pw.println("// " + f.getEntryPoint());
      if (r.decompileCompleted()) pw.println(r.getDecompiledFunction().getC()); else pw.println("// failed");
    }
    pw.close();
  }
}
