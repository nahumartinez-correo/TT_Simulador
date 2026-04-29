# TT Simulador

Simulador local para la primera fase de aprovisionamiento de stock T&T desde Mosaic.

## Requisitos

- Windows
- Python 3.11+ recomendado
- SwitchDemand configurado para enrutar `bin=001600000000` al simulador local

Bloque sugerido en `SwitchDemand.ini`:

```ini
[port15]
servId=1
descripcion=Simulador ECOMTT Local
bin=001600000000
ip=127.0.0.1
port=9999
```

## Ejecucion

```powershell
python app.py
```

## Uso

1. Levantar el listener con `Start`.
2. Cargar uno o mas lotes por `NIS + CodTT`.
3. Elegir el modo de respuesta del lote:
   - `OK`
   - `SIN_STOCK`
   - `ERROR_TECNICO`
   - `TIMEOUT`
4. Desde Mosaic ejecutar `Jefe de Oficina -> Otras Actividades -> Stock T&T`.
5. Verificar en la grilla de historial el request y la response.

## Contrato implementado

- `bit 2 = 0x16`
- `bit 3 = 910020`
- `bit 109 request = Version(4) + Operacion(2) + NIS(5) + CodTT(2) + Cantidad(5) + Node(8) + Operador(5)`
- `bit 109 response = Version(4) + Operacion(2) + Resultado(2) + NIS(5) + CodTT(2) + Letra(1) + Desde(8) + Hasta(8) + CantidadOtorgada(5)`

Resultados funcionales:

- `00`: bloque otorgado completo
- `01`: sin stock
- `96`: error tecnico
