import unittest
import asyncio
import queue
import base64
import os
from types import SimpleNamespace
from unittest.mock import patch
import ld13
from ld13 import rgb_packet, output_rgb, hex_rgb, as_hex, BluetoothWorker, ON, UUID

class Tests(unittest.TestCase):
    def test_packet(self):
        self.assertEqual(rgb_packet((255,0,128)), bytes.fromhex("7E FF 05 03 FF 00 80 FF EF"))
    def test_brightness(self):
        self.assertEqual(output_rgb("#ff8040",50,True),(128,64,32))
        self.assertEqual(output_rgb("#ff8040",100,False),(0,0,0))
    def test_effects(self):
        self.assertEqual(output_rgb("#ffffff",100,True,"Arco-íris",0),(255,0,0))
        self.assertEqual(output_rgb("#ff0000",100,True,"Respiração",.25),(255,0,0))
    def test_hex(self):
        self.assertEqual(as_hex(hex_rgb("#A1B2C3")),"#a1b2c3")
        with self.assertRaises(ValueError):hex_rgb("invalid")
    def test_reset_launches_elevated_powershell(self):
        with patch.object(ld13.sys,"platform","win32"), patch.dict(os.environ,{"LD13_SKIP_BT_RESET":"0"}), patch.object(ld13.subprocess,"run",return_value=SimpleNamespace(returncode=0)) as run:
            status,_=ld13.reset_bluetooth()
            self.assertEqual(status,"Reiniciado")
            argv=run.call_args.args[0]
            script=base64.b64decode(argv[-1]).decode("utf-16-le")
            self.assertIn("-Verb RunAs",script)
            self.assertIn("-Wait",script)
            self.assertIn("Generic Bluetooth Radio",ld13.BLUETOOTH_RESET_SCRIPT)
            self.assertIn("finally",ld13.BLUETOOTH_RESET_SCRIPT)
            self.assertIn("Enable-PnpDevice -InstanceId $id",ld13.BLUETOOTH_RESET_SCRIPT)

    def test_reset_not_approved_or_adapter_missing(self):
        with patch.object(ld13.sys,"platform","win32"), patch.dict(os.environ,{"LD13_SKIP_BT_RESET":"0"}):
            for code in (1,2,3):
                with patch.object(ld13.subprocess,"run",return_value=SimpleNamespace(returncode=code)):
                    self.assertEqual(ld13.reset_bluetooth()[0],"Aviso")

    def test_reset_opt_out(self):
        with patch.object(ld13.sys,"platform","win32"), patch.dict(os.environ,{"LD13_SKIP_BT_RESET":"1"}), patch.object(ld13.subprocess,"run") as run:
            self.assertEqual(ld13.reset_bluetooth()[0],"Ignorado")
            run.assert_not_called()

    def test_worker(self):
        async def scenario():
            messages=[]
            worker=BluetoothWorker(queue.Queue())
            class FakeClient:
                def __init__(self,*a,**kw):self.is_connected=True
                async def __aenter__(self):return self
                async def __aexit__(self,*a):self.is_connected=False
                async def write_gatt_char(self,uuid,data,response):
                    messages.append((uuid,data,response))
            worker.set_rgb((255,0,0),True)
            task=asyncio.create_task(worker.loop(FakeClient))
            await asyncio.sleep(.3)
            worker.set_rgb((0,0,0),False)
            await asyncio.sleep(.3)
            worker.stop.set()
            await asyncio.wait_for(task,2)
            self.assertEqual(messages,[(UUID,ON,True),(UUID,rgb_packet((255,0,0)),True),(UUID,rgb_packet((0,0,0)),True)])
        asyncio.run(scenario())

if __name__=="__main__":unittest.main()
