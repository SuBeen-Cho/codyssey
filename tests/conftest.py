"""테스트 공통 준비: 스크립트를 모듈로 불러오고, 임시 폴더에 후보를 한 번 만들어 테스트마다 복사해 쓴다."""
import importlib.util
import os
import shutil

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_script(name):
    path = os.path.join(REPO, "scripts", name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def gen():
    return load_script("generate_t01_public_samples")


@pytest.fixture(scope="session")
def chk():
    return load_script("check_t01_candidates")


@pytest.fixture(scope="session")
def rev():
    return load_script("review_t01_candidates")


@pytest.fixture(scope="session")
def val():
    return load_script("validate_t01_package")


def copy_inputs(dst):
    """생성에 필요한 입력(브리프, 프롬프트)만 dst 로 복사한다."""
    os.makedirs(os.path.join(dst, "fixtures"), exist_ok=True)
    shutil.copyfile(os.path.join(REPO, "fixtures", "t01_briefs.json"), os.path.join(dst, "fixtures", "t01_briefs.json"))
    shutil.copytree(os.path.join(REPO, "prompts"), os.path.join(dst, "prompts"))


@pytest.fixture(scope="session")
def base_workspace(tmp_path_factory, gen, chk, rev):
    """생성 -> 규격 검사 -> 검수 기록 채우기까지 마친 작업 폴더 (세션당 한 번)."""
    root = str(tmp_path_factory.mktemp("base"))
    copy_inputs(root)
    cwd = os.getcwd()
    os.chdir(root)
    try:
        assert gen.main(["--root", "."]) == 0
        assert chk.main(["--root", "."]) == 0
        assert rev.main(["--root", ".", "--fill-auto"]) == 0
    finally:
        os.chdir(cwd)
    return root


@pytest.fixture
def ws(base_workspace, tmp_path, monkeypatch):
    """세션 작업 폴더를 테스트마다 새로 복사하고 그 폴더로 이동한다."""
    root = str(tmp_path / "ws")
    shutil.copytree(base_workspace, root)
    monkeypatch.chdir(root)
    return root


@pytest.fixture
def inputs_only(tmp_path, monkeypatch):
    """브리프와 프롬프트만 있는 빈 작업 폴더."""
    root = str(tmp_path / "in")
    copy_inputs(root)
    monkeypatch.chdir(root)
    return root
