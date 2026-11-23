"""Real Windows mutex and local socket only; never opens a camera/history."""
import socket
from field_replacement.jig.checker.single_instance import AppInstance


def test_existing_port_is_not_claimed():
    with socket.socket() as server:
        server.bind(('127.0.0.1',0));server.listen()
        port=server.getsockname()[1];instance=AppInstance(port)
        try:assert not instance.available
        finally:instance.close()


def test_claim_released_without_starting_any_service():
    with socket.socket() as probe:probe.bind(('127.0.0.1',0));port=probe.getsockname()[1]
    one=AppInstance(port)
    try:
        assert one.available
        import os
        if os.name=='nt':
            two=AppInstance(port)
            try:assert not two.available
            finally:two.close()
    finally:one.close()
    three=AppInstance(port)
    try:assert three.available
    finally:three.close()
