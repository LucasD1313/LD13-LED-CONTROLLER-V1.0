# LD13 LED CONTROLLER

Software desenvolvido em Python para controle de fitas LED RGB via Bluetooth Low Energy (BLE) no Windows, com interface gráfica, ajuste de cores, brilho, efeitos dinâmicos e conexão automática. Compatível com controladoras LEDBLE que utilizam o protocolo descrito abaixo.

O projeto permite controlar a fita diretamente pelo computador, dispensando o aplicativo do celular.

## Recursos

- Interface gráfica escura com seletor RGB e hexadecimal
- Controle de brilho, estado ligado/desligado e cores favoritas
- Efeitos arco-íris e respiração com velocidade ajustável
- Descoberta automática de dispositivos LEDBLE e reconexão
- Minimização na bandeja e persistência de preferências

## Requisitos

- Windows 10 ou 11 com adaptador Bluetooth LE
- Python 3.12 (para execução pelo código-fonte)
- Controladora LEDBLE compatível com o protocolo indicado abaixo

## Download e execução

[Baixar o pacote LD13 LED CONTROLLER v1.0 (ZIP)](LD13_LED_CONTROLLER_1_0.zip).

Baixe o repositório, extraia os arquivos e abra `INICIAR.bat`.

Ou, no PowerShell, na pasta do projeto:

```powershell
python -m pip install -r requirements.txt
python ld13.py
```

Deixe a fita alimentada e desconecte o aplicativo do celular. Caso haja mais de uma fita LEDBLE por perto, informe o endereço da sua controladora antes de executar:

```powershell
$env:LD13_LED_MAC = "AA:BB:CC:DD:EE:FF"
python ld13.py
```

## Executável para Windows

Execute `GERAR_EXE.bat`. O PyInstaller criará `dist/LD13 LED CONTROLLER.exe`.
O executável resultante não precisará de uma instalação separada do Python.

## Protocolo

- Serviço: `0000ffe0-0000-1000-8000-00805f9b34fb`
- Característica de escrita: `0000ffe1-0000-1000-8000-00805f9b34fb`
- Comando inicial: `7E FF 04 01 FF FF FF FF EF`
- Cor RGB: `7E FF 05 03 R G B FF EF`

Os comandos foram experimentados com uma controladora LEDBLE-00. Outras versões podem utilizar protocolos diferentes. O desligamento por software envia RGB preto (não corta a alimentação). Brilho e efeitos são processados pelo computador.

## Testes

```powershell
python -m unittest -v test_ld13
```

Os testes verificam os pacotes RGB, brilho, efeitos e comunicação simulada. A detecção automática e o instalador desta edição ainda precisam ser validados com hardware real.

## Solução de problemas

- Feche o aplicativo do celular antes de conectar.
- Verifique se o Bluetooth LE do Windows está ativo e se a fita está alimentada.
- Se o Windows não localizar a fita, reinicie o Bluetooth e desconecte/reconecte a controladora.
- O modo automático exige uma única controladora LEDBLE próxima; com mais de uma, defina o MAC conforme indicado acima.

## Autor

Lucas Duarte Carvalho — LD13
