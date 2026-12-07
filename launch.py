"""Prepare and run the local app with its own Python environment."""
import argparse
from importlib.metadata import PackageNotFoundError, version
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import venv
import webbrowser
from urllib.request import urlopen

from prepare_ocr import prepare, rapid_model_paths

ROOT = Path(__file__).resolve().parent
ENV = ROOT / '.ocr-venv'
WINDOWS = os.name == 'nt'
MAC = sys.platform == 'darwin'
BIN = ENV / ('Scripts' if WINDOWS else 'bin')
PYTHON = BIN / ('python.exe' if WINDOWS else 'python')
MODELS = ROOT / '.ocr-models'
DOCLING_FILES = [
    'docling-project--docling-layout-heron/config.json',
    'docling-project--docling-layout-heron/preprocessor_config.json',
    'docling-project--docling-layout-heron/model.safetensors',
    'docling-project--docling-models/model_artifacts/tableformer/fast/tm_config.json',
    'docling-project--docling-models/model_artifacts/tableformer/fast/tableformer_fast.safetensors',
]


def install_python():
    requirements = ROOT / 'requirements-ocr.txt'
    pins = []
    for path in (ROOT / 'requirements.txt', requirements):
        pins.extend(line for line in path.read_text(encoding='utf-8').splitlines() if '==' in line)
    if MAC:
        pins = [pin.removesuffix('+cpu') for pin in pins]

    for pin in pins:
        name, expected = pin.split('==', 1)
        try:
            if version(name) == expected:
                continue
        except PackageNotFoundError:
            pass
        break
    else:
        return

    print('Устанавливаем библиотеки Python…', flush=True)
    args = pins if MAC else ['-r', str(requirements), '--extra-index-url', 'https://download.pytorch.org/whl/cpu']
    subprocess.run([sys.executable, '-m', 'pip', 'install', *args], check=True)


def install_node():
    dependencies = json.loads((ROOT / 'package.json').read_text(encoding='utf-8'))['dependencies']
    for name in ('tesseract.js', 'tesseract.js-core'):
        try:
            installed = json.loads((ROOT / 'node_modules' / name / 'package.json').read_text(encoding='utf-8'))
            if installed['version'] == dependencies[name]:
                continue
        except (OSError, ValueError, KeyError):
            pass
        break
    else:
        return
    npm = shutil.which('npm.cmd' if WINDOWS else 'npm')
    if not npm:
        raise RuntimeError('Не найден npm. Переустановите Node.js с npm и повторите запуск.')
    print('Устанавливаем Tesseract.js и зависимости сайта…', flush=True)
    subprocess.run([npm, 'ci', '--ignore-scripts', '--no-audit', '--no-fund'], check=True)


def install_models():
    for path in rapid_model_paths(MODELS):
        prepare(path)
    docling = MODELS / 'docling'
    if all((path := docling / name).is_file() and path.stat().st_size > 0 for name in DOCLING_FILES):
        return
    print('Скачиваем модели структуры страниц Docling…', flush=True)
    tool = BIN / ('docling-tools.exe' if WINDOWS else 'docling-tools')
    subprocess.run([str(tool), 'models', 'download', 'layout', 'tableformer',
                    '--output-dir', str(docling)], check=True)
    if not all((docling / name).is_file() for name in DOCLING_FILES):
        raise RuntimeError('Не удалось подготовить все модели Docling. Повторите запуск.')


def existing_server(port):
    url = f'http://127.0.0.1:{port}'
    try:
        with urlopen(f'{url}/api/health', timeout=1) as response:
            if json.load(response).get('app') != 'admissions-document-processor':
                return False
    except (OSError, ValueError, AttributeError):
        return False
    print(f'Приём · Документы: {url}', flush=True)
    webbrowser.open(url)
    return True


def main():
    parser = argparse.ArgumentParser(description='Подготовка и запуск Algoritmi')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--setup-only', action='store_true')
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error('Порт должен быть от 1 до 65535.')
    os.chdir(ROOT)
    if sys.version_info[:2] != (3, 12):
        raise RuntimeError('Для запуска нужен Python 3.12: https://www.python.org/downloads/')
    if MAC and platform.machine() != 'arm64':
        raise RuntimeError('Для Docling на macOS нужен Mac с Apple Silicon и Python 3.12 для arm64.')
    if not args.setup_only and existing_server(args.port):
        return 0
    if not shutil.which('node'):
        raise RuntimeError('Установите Node.js с npm, затем снова запустите проект: https://nodejs.org/')
    if Path(sys.prefix).resolve() != ENV.resolve():
        if not PYTHON.is_file():
            print('Создаём окружение Python…', flush=True)
            venv.EnvBuilder(with_pip=True).create(ENV)
        command = [str(PYTHON), '-X', 'utf8', str(ROOT / 'launch.py'), *sys.argv[1:]]
        if WINDOWS:
            return subprocess.call(command)
        os.execv(command[0], command)

    install_python()
    install_node()
    install_models()
    if args.setup_only:
        print('Зависимости и модели Algoritmi готовы.')
        return 0
    environment = {**os.environ, 'OCR_PYTHON': str(PYTHON), 'OCR_MODEL_DIR': str(MODELS)}
    command = [str(PYTHON), '-u', '-X', 'utf8', 'server.py', '--port', str(args.port), '--open']
    if WINDOWS:
        return subprocess.call(command, env=environment)
    os.execve(command[0], command, environment)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f'Algoritmi: {error}', file=sys.stderr)
        raise SystemExit(1)
    except KeyboardInterrupt:
        raise SystemExit(130)
