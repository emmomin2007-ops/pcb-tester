"""Marca do patch ao lado do QEMU do pcbsim: aviso quando o QEMU está desatualizado."""

from pathlib import Path

from pcbsim import qemu


def _qemu_falso(raiz: Path) -> Path:
    exe = raiz / "bin" / "qemu-system-xtensa"
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    return exe


def test_hash_do_patch_e_estavel():
    h = qemu.hash_patch()
    assert len(h) == 64 and h == qemu.hash_patch()


def test_sem_qemu_nao_avisa():
    assert qemu.aviso_patch(None) is None


def test_marca_igual_nao_avisa(tmp_path):
    exe = _qemu_falso(tmp_path)
    m = qemu.marca_patch(exe)
    m.parent.mkdir(parents=True)
    m.write_text(qemu.hash_patch() + "\n")
    assert qemu.aviso_patch(str(exe)) is None


def test_marca_diferente_avisa(tmp_path):
    exe = _qemu_falso(tmp_path)
    m = qemu.marca_patch(exe)
    m.parent.mkdir(parents=True)
    m.write_text("0" * 64)
    assert "instalar-qemu --compilar" in qemu.aviso_patch(str(exe))


def test_qemu_do_pcbsim_sem_marca_avisa(tmp_path, monkeypatch):
    monkeypatch.setattr(qemu, "QEMU_PCBSIM_HOME", tmp_path)
    exe = _qemu_falso(tmp_path)
    assert "marca" in qemu.aviso_patch(str(exe))


def test_outro_qemu_sem_marca_fica_calado(tmp_path, monkeypatch):
    monkeypatch.setattr(qemu, "QEMU_PCBSIM_HOME", tmp_path / "pcbsim")
    exe = _qemu_falso(tmp_path / "oficial")
    assert qemu.aviso_patch(str(exe)) is None
