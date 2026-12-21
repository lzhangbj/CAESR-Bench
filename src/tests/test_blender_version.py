from types import SimpleNamespace
from unittest.mock import patch

import pytest

from caesrbench.runtime import blender_version as guard
from caesrbench.tasks.d1_common.oracle_scene import blender_executable


@pytest.mark.parametrize('version',['4.2.23','4.5.2','4.5.4','5.0.0'])
def test_rejects_other_versions_before_workload(version):
    with patch.object(guard.shutil,'which',return_value='/fake/blender'), \
            patch.object(guard.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout=f'Blender {version} LTS\n')):
        with pytest.raises(ValueError,match='requires Blender 4.5.3'):
            guard.verify_executable('blender')


def test_accepts_required_version_and_checks_runtime():
    with patch.object(guard.shutil,'which',return_value='/fake/blender'), \
            patch.object(guard.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='Blender 4.5.3 LTS\n')):
        assert guard.verify_executable('blender')=='/fake/blender'
    guard.require_runtime((4,5,3))
    with pytest.raises(ValueError):guard.require_runtime((4,2,23))


@pytest.mark.parametrize('stdout,code',[('',0),('Blender 4.5.3 LTS\n',1),('not Blender',0)])
def test_malformed_or_failed_probe_is_rejected(stdout,code):
    with patch.object(guard.shutil,'which',return_value='/fake/blender'), \
            patch.object(guard.subprocess,'run',return_value=SimpleNamespace(returncode=code,stdout=stdout)):
        with pytest.raises(ValueError):guard.verify_executable('blender')


def test_explicit_old_oracle_binary_does_not_silently_fall_back(tmp_path):
    binary=tmp_path/'blender';binary.touch()
    with patch.object(guard.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='Blender 4.2.23 LTS\n')):
        with pytest.raises(ValueError,match='4.2.23'):
            blender_executable(binary)
