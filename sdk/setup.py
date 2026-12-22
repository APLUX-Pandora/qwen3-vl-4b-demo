from pathlib import Path
import shutil
from setuptools import Distribution, find_packages, setup
from setuptools.command.build_py import build_py
from wheel.bdist_wheel import bdist_wheel

ROOT = Path(__file__).parent


class Build(build_py):
    def run(self):
        assets = ROOT / "lib" if (ROOT / "lib/libqwen3_vl.so").is_file() else ROOT
        library = assets / "libqwen3_vl.so"
        if not library.is_file():
            raise RuntimeError("Missing sdk/lib/libqwen3_vl.so; obtain the matching SDK delivery before installation")
        with library.open("rb") as stream:
            header = stream.read(20)
        if header[:6] != b"\x7fELF\x02\x01" or int.from_bytes(header[18:20], "little") != 183:
            raise RuntimeError("The SDK library must be a 64-bit little-endian AArch64 ELF")
        super().run()
        dst = Path(self.build_lib) / "_qwen3_vl_native"
        if dst.exists():
            shutil.rmtree(dst)
        dst.mkdir()
        (dst / "__init__.py").write_text('"""Native Qwen3-VL-4B runtime assets."""\n')
        shutil.copy2(library, dst / library.name)
        ffmpeg_dir = assets / "ffmpeg"
        if ffmpeg_dir.is_dir() and not ffmpeg_dir.is_symlink():
            shutil.copytree(ffmpeg_dir, dst / "ffmpeg", dirs_exist_ok=True)
        runtime = assets / "qnn248"
        if runtime.is_dir() and not runtime.is_symlink():
            shutil.copytree(runtime, dst / "qnn248", dirs_exist_ok=True)
        pnpu_dir = assets / "pnpu"
        if pnpu_dir.is_dir() and not pnpu_dir.is_symlink():
            shutil.copytree(pnpu_dir, dst / "pnpu", dirs_exist_ok=True, symlinks=True)


class Binary(Distribution):
    def has_ext_modules(self):
        return True


class Wheel(bdist_wheel):
    def get_tag(self):
        return ("py3", "none", "linux_aarch64")


setup(
    packages=find_packages("python"),
    package_dir={"": "python"},
    cmdclass={"build_py": Build, "bdist_wheel": Wheel},
    distclass=Binary,
)
