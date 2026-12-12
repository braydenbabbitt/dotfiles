import os
import tempfile
import unittest

import collect


class CpuTest(unittest.TestCase):
    def test_usage_between_samples(self):
        before = collect.parse_cpu_times(
            "cpu  100 0 100 700 100 0 0 0 0 0\n"
            "cpu0 50 0 50 350 50 0 0 0 0 0\n"
            "cpu1 50 0 50 350 50 0 0 0 0 0\n"
            "intr 12345\n"
        )
        after = collect.parse_cpu_times(
            "cpu  150 0 150 950 100 0 0 0 0 0\n"
            "cpu0 100 0 100 450 50 0 0 0 0 0\n"
            "cpu1 50 0 50 500 50 0 0 0 0 0\n"
        )
        usage = collect.cpu_usage(before, after)
        self.assertAlmostEqual(usage[0], 100 / 350 * 100)
        self.assertAlmostEqual(usage[1], 50.0)
        self.assertAlmostEqual(usage[2], 0.0)

    def test_quarter_busy(self):
        before = collect.parse_cpu_times("cpu  0 0 0 0 0 0 0 0 0 0\n")
        after = collect.parse_cpu_times("cpu  20 0 5 50 25 0 0 0 0 0\n")
        self.assertAlmostEqual(collect.cpu_usage(before, after)[0], 25.0)

class MemTest(unittest.TestCase):
    def test_meminfo(self):
        mem = collect.parse_meminfo(
            "MemTotal:       32000000 kB\n"
            "MemFree:         1000000 kB\n"
            "MemAvailable:   24000000 kB\n"
            "SwapTotal:       8000000 kB\n"
            "SwapFree:        6000000 kB\n"
        )
        self.assertEqual(mem["mem_total"], 32000000 * 1024)
        self.assertEqual(mem["mem_used"], 8000000 * 1024)
        self.assertEqual(mem["swap_total"], 8000000 * 1024)
        self.assertEqual(mem["swap_used"], 2000000 * 1024)

ROUTE_HEADER = "Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\n"


class RouteTest(unittest.TestCase):
    def test_default_route(self):
        text = ROUTE_HEADER + (
            "docker0\t000011AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0\n"
            "wlan0\t00000000\t0101A8C0\t0003\t0\t0\t600\t00000000\t0\t0\t0\n"
        )
        self.assertEqual(collect.default_route_iface(text), "wlan0")

    def test_no_default_route(self):
        text = ROUTE_HEADER + "docker0\t000011AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0\n"
        self.assertIsNone(collect.default_route_iface(text))

NET_DEV_HEADER = (
    "Inter-|   Receive                                                |  Transmit\n"
    " face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed\n"
)


def net_dev(rx, tx):
    return NET_DEV_HEADER + (
        f"    lo: 999 1 0 0 0 0 0 0 999 1 0 0 0 0 0 0\n"
        f" wlan0: {rx} 10 0 0 0 0 0 0 {tx} 10 0 0 0 0 0 0\n"
    )


class NetRatesTest(unittest.TestCase):
    def test_rates_per_second(self):
        before = collect.parse_net_dev(net_dev(1000, 500))
        after = collect.parse_net_dev(net_dev(5000, 1500))
        self.assertEqual(collect.net_rates(before, after, "wlan0", 2.0), (2000.0, 500.0))

    def test_counter_reset_is_zero(self):
        before = collect.parse_net_dev(net_dev(5000, 1500))
        after = collect.parse_net_dev(net_dev(100, 100))
        self.assertEqual(collect.net_rates(before, after, "wlan0", 2.0), (0.0, 0.0))

class IwLinkTest(unittest.TestCase):
    def test_bitrates(self):
        text = (
            "Connected to aa:bb:cc:dd:ee:ff (on wlan0)\n"
            "\tSSID: home\n"
            "\trx bitrate: 68.0 MBit/s 80MHz HE-MCS 1 HE-NSS 1 HE-GI 1 HE-DCM 0\n"
            "\ttx bitrate: 144.1 MBit/s 80MHz HE-MCS 1 HE-NSS 2 HE-GI 0 HE-DCM 0\n"
        )
        self.assertEqual(collect.parse_iw_link(text), (68.0, 144.1))

    def test_not_connected(self):
        self.assertIsNone(collect.parse_iw_link("Not connected.\n"))

def make_hwmon(root, index, name, sensors):
    path = os.path.join(root, f"hwmon{index}")
    os.makedirs(path)
    with open(os.path.join(path, "name"), "w") as f:
        f.write(name + "\n")
    for n, (label, millideg) in enumerate(sensors, start=1):
        with open(os.path.join(path, f"temp{n}_label"), "w") as f:
            f.write(label + "\n")
        with open(os.path.join(path, f"temp{n}_input"), "w") as f:
            f.write(f"{millideg}\n")


class TemperatureTest(unittest.TestCase):
    def test_k10temp_tctl(self):
        with tempfile.TemporaryDirectory() as root:
            make_hwmon(root, 0, "nvme", [("Composite", 40000)])
            make_hwmon(root, 4, "k10temp", [("Tccd1", 51750), ("Tctl", 54875)])
            self.assertEqual(collect.cpu_temperature(root), 54.875)

    def test_coretemp_package(self):
        with tempfile.TemporaryDirectory() as root:
            make_hwmon(root, 1, "coretemp", [("Core 0", 50000), ("Package id 0", 61000)])
            self.assertEqual(collect.cpu_temperature(root), 61.0)

    def test_no_cpu_sensor(self):
        with tempfile.TemporaryDirectory() as root:
            make_hwmon(root, 0, "nvme", [("Composite", 40000)])
            self.assertIsNone(collect.cpu_temperature(root))


if __name__ == "__main__":
    unittest.main()
