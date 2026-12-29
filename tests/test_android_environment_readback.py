import subprocess
from unittest.mock import Mock
import pytest
import mobile_app_environment as env


def test_fresh_retry_on_read_failure_only():
    phone = env.Android('adb','serial','com.kfb.model')
    root = object()
    phone.source = Mock(side_effect=[subprocess.TimeoutExpired('private', 15), root])
    notes = []
    view = env._AndroidReadback(phone, notes.append)
    assert view.source() is root and phone.source.call_count == 2
    assert len(notes) == 1 and 'private' not in notes[0]
    phone.tap = Mock(side_effect=subprocess.TimeoutExpired('private',15))
    with pytest.raises(subprocess.TimeoutExpired):
        view.tap(1,2)
    phone.tap.assert_called_once()


@pytest.mark.parametrize('error', [env.EnvironmentBlocked('wrong app'), env.ET.ParseError('secret'),
                                    subprocess.CalledProcessError(1,'private'),ValueError('bad')])
def test_no_foreground_bypass_or_private_fields(error):
    phone = env.Android('adb','serial','com.kfb.model')
    phone.source = Mock(side_effect=error)
    view = env._AndroidReadback(phone, lambda _: None)
    with pytest.raises(env.EnvironmentBlocked) as caught:
        view.source()
    assert phone.source.call_count == (1 if isinstance(error,env.EnvironmentBlocked) else 2)
    assert not any(t in str(caught.value) for t in ('secret','private','bad'))
