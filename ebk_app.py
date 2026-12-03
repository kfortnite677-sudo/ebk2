import os
import sys
import threading
import subprocess
import time

import psutil
import webview


def resource(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


class Sensors:
    """Reads CPU/GPU temperatures through LibreHardwareMonitorLib (needs admin)."""

    CPU_PRIORITY = ["CPU Package", "Core (Tctl/Tdie)", "Core Max", "Tctl/Tdie", "CPU Core", "Core Average"]

    def __init__(self):
        self.pc = None
        self.err = "Starting sensors..."
        self.ready = False
        self.lock = threading.Lock()
        self._resolver = None
        self._wmi_cache = (0, None)

    def start(self):
        try:
            self._init()
            self.err = None
        except Exception as e:
            self.err = "%s: %s" % (type(e).__name__, e)
        self.ready = True

    def _init(self):
        libs = resource("libs")
        dll = os.path.join(libs, "LibreHardwareMonitorLib.dll")
        if not os.path.isfile(dll):
            raise FileNotFoundError("LibreHardwareMonitorLib.dll was not bundled")
        sys.path.append(libs)
        import clr  # pythonnet
        from System import AppDomain, ResolveEventHandler
        from System.Reflection import Assembly

        def resolve(sender, args):
            name = str(args.Name).split(",")[0]
            path = os.path.join(libs, name + ".dll")
            if os.path.isfile(path):
                return Assembly.LoadFrom(path)
            return None

        # Resolves HidSharp, System.Memory etc. from our libs folder, ignoring version mismatches.
        self._resolver = ResolveEventHandler(resolve)
        AppDomain.CurrentDomain.add_AssemblyResolve(self._resolver)
        Assembly.LoadFrom(dll)
        clr.AddReference("LibreHardwareMonitorLib")
        from LibreHardwareMonitor.Hardware import Computer

        pc = Computer()
        pc.IsCpuEnabled = True
        pc.IsGpuEnabled = True
        pc.Open()
        self.pc = pc

    def _wmi_cpu(self):
        now = time.time()
        if now - self._wmi_cache[0] < 5:
            return self._wmi_cache[1]
        val = None
        try:
            out = subprocess.check_output(
                ["powershell", "-NoProfile", "-Command",
                 "(Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature | "
                 "Select-Object -First 1).CurrentTemperature"],
                creationflags=0x08000000, timeout=6, text=True)
            val = float(out.strip()) / 10.0 - 273.15
        except Exception:
            val = None
        self._wmi_cache = (now, val)
        return val

    def read(self):
        cpu = gpu = None
        cpu_name = gpu_name = ""
        if self.pc is not None:
            with self.lock:
                cpu_named, cpu_cores, any_cpu = {}, [], []
                gpus = []
                for hw in self.pc.Hardware:
                    ht = str(hw.HardwareType)
                    is_cpu = ht == "Cpu"
                    is_gpu = ht.startswith("Gpu")
                    if not (is_cpu or is_gpu):
                        continue
                    g_named, g_all = {}, []
                    for u in [hw] + list(hw.SubHardware):
                        u.Update()
                        for s in u.Sensors:
                            if str(s.SensorType) != "Temperature" or s.Value is None:
                                continue
                            v, n = float(s.Value), str(s.Name)
                            if v <= 0 or v > 125:
                                continue
                            if is_cpu:
                                cpu_named[n] = v
                                any_cpu.append(v)
                                if n.startswith("Core #"):
                                    cpu_cores.append(v)
                                cpu_name = cpu_name or str(hw.Name)
                            else:
                                g_named[n] = v
                                g_all.append(v)
                    if is_gpu and g_all:
                        t = g_named.get("GPU Core", max(g_all))
                        gpus.append((0 if ht != "GpuIntel" else 1, t, str(hw.Name)))
                for p in self.CPU_PRIORITY:
                    if p in cpu_named:
                        cpu = cpu_named[p]
                        break
                if cpu is None and cpu_cores:
                    cpu = max(cpu_cores)
                if cpu is None and any_cpu:
                    cpu = max(any_cpu)
                if gpus:
                    gpus.sort(key=lambda g: g[0])
                    gpu, gpu_name = gpus[0][1], gpus[0][2]
        if cpu is None:
            cpu = self._wmi_cpu()
        return cpu, gpu, cpu_name, gpu_name


SENS = Sensors()


class Api:
    def stats(self):
        cpu, gpu, cpu_name, gpu_name = SENS.read()
        vm = psutil.virtual_memory()
        drive = os.environ.get("SystemDrive", "C:") + "\\"
        du = psutil.disk_usage(drive)
        err = SENS.err
        if err is None and cpu is None and gpu is None:
            err = "No temperature sensors reported. Run as administrator."
        return {
            "cpu_temp": cpu, "gpu_temp": gpu,
            "cpu_name": cpu_name, "gpu_name": gpu_name,
            "ram_used": vm.used / 1e9, "ram_total": vm.total / 1e9, "ram_pct": vm.percent,
            "disk_name": drive[:2], "disk_used": du.used / 1e9, "disk_total": du.total / 1e9,
            "disk_free": du.free / 1e9, "disk_pct": du.percent,
            "sensor_err": err,
        }


def main():
    threading.Thread(target=SENS.start, daemon=True).start()
    webview.create_window(
        "EBK Tweaking Software",
        resource("index.html"),
        js_api=Api(),
        width=1240,
        height=800,
        min_size=(900, 620),
        background_color="#050506",
    )
    webview.start()


if __name__ == "__main__":
    main()
