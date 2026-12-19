"""Verify the production server protocol with an independent reference implementation."""
import json
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"demo"))
from assess import TRUTH
from experiment import stop, wait_record
from storage import StorageUnavailable, storage


def expected(key):
    value = 2166136261
    for i in range(1024):
        word = ((key+1)*2654435761+i*2246822519) & 0xffffffff
        value = ((value^word)*16777619) & 0xffffffff
    return value


def case(build,root,scenario,variant,location,oracle):
    log = root/(scenario+variant+".ndjson")
    with log.open("x") as out:
        server = subprocess.Popen([build/"traceos-demo-server","--scenario",scenario,"--variant",variant,
                                   "--rounds","1","--workers","3","--data-dir",location],stdout=out)
        try:
            ready=wait_record(log,server)
            for key,value in enumerate(oracle):
                with socket.create_connection(("127.0.0.1",ready["port"]),timeout=2) as sock:
                    with sock.makefile("rb") as stream:
                        request=struct.pack("!II",1,key)
                        sock.sendall(request[:3])
                        sock.sendall(request[3:])
                        for seq in range(5):
                            kind,reply=struct.unpack("!II",stream.read(8))
                            if kind==4:
                                assert reply==value
                                break
                            assert kind==2 and reply==seq
                            sock.sendall(struct.pack("!II",3,seq))
                        else:
                            raise AssertionError("response missing")
            client = subprocess.run([build/"traceos-demo-client","--port",str(ready["port"]),"--rounds","1",
                                     "--rate","60","--concurrency","3","--duration-ms","300"],
                                    capture_output=True,text=True,check=True,timeout=4)
            app=json.loads(client.stdout)
            assert app["offered"]==18 and app["completed"]+app["missed_slots"]==18
            assert app["completed"]>0 and app["failed"]==app["wrong_replies"]==0
            assert len(app["request_latencies_ns"])==app["completed"] and app["end_ns"]>app["start_ns"]
        finally:
            stop(server)
        assert server.returncode==0
    summary=json.loads(log.read_text().splitlines()[-1])
    assert summary["completed"]==64+app["completed"] and summary["failed"]==0


def failure_paths(build):
    with socket.socket() as peer:
        peer.bind(("127.0.0.1",0))
        command=[build/"traceos-demo-client","--port",str(peer.getsockname()[1]),"--duration-ms","500",
                 "--rate","1","--concurrency","1","--rounds","1"]
        refused=subprocess.run(command,capture_output=True,text=True,check=True,timeout=3)
        counters=json.loads(refused.stdout)
        assert counters["completed"]==0 and counters["failed"]==1 and counters["wrong_replies"]==0
        peer.listen(1)
        peer.settimeout(3)
        client=subprocess.Popen(command,stdout=subprocess.PIPE,text=True)
        try:
            conn,_=peer.accept()
            with conn,conn.makefile("rb") as data:
                assert data.read(8)==struct.pack("!II",1,0)
                conn.sendall(struct.pack("!II",4,expected(0)^1))
            output,_=client.communicate(timeout=3)
            assert client.returncode==2 and json.loads(output)["wrong_replies"]==1
        finally:
            stop(client)


def main(build):
    failure_paths(build)
    oracle=[expected(k) for k in range(64)]
    try:
        location,_=storage()
    except StorageUnavailable as exc:
        location=None
        print("Disk scenario unavailable:",exc)
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        for scenario in TRUTH:
            if scenario=="disk" and location is None:
                continue
            for variant in ("corrected","inefficient"):
                case(build,root,scenario,variant,str(location or root),oracle)
    for args in (["--workers","0"],["--scenario","unknown"],["--rounds","1","--rounds","2"]):
        assert subprocess.run([build/"traceos-demo-server",*args],capture_output=True,timeout=2).returncode!=0
    print("All available variants matched the independent 64-key oracle and benchmark client.")


if __name__=="__main__":
    main(Path(sys.argv[1]))
