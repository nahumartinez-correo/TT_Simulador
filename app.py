from __future__ import annotations

import socket
import threading
import time
import tkinter as tk
from dataclasses import dataclass, field
from queue import Empty, Queue
from tkinter import messagebox, ttk

try:
    from iso8583_ecomtt import build_response, parse_message
except ModuleNotFoundError:
    from .iso8583_ecomtt import build_response, parse_message


@dataclass
class StockLot:
    nis: str
    codtt: str
    desde: int
    hasta: int
    letra: str
    mode: str
    current: int = field(init=False)

    def __post_init__(self) -> None:
        self.current = self.desde

    @property
    def available(self) -> int:
        return max(0, self.hasta - self.current + 1)


class SimulatorState:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._lots: list[StockLot] = []

    def add_lot(self, lot: StockLot) -> None:
        with self._lock:
            self._lots.append(lot)

    def delete_lot(self, index: int) -> None:
        with self._lock:
            if 0 <= index < len(self._lots):
                self._lots.pop(index)

    def snapshot(self) -> list[StockLot]:
        with self._lock:
            return [lot for lot in self._lots]

    def resolve_request(self, nis: str, codtt: str, cantidad: int) -> tuple[str, dict[str, str] | None]:
        with self._lock:
            for lot in self._lots:
                if lot.nis != nis or lot.codtt != codtt:
                    continue

                if lot.mode == "TIMEOUT":
                    return "TIMEOUT", None
                if lot.mode == "ERROR_TECNICO":
                    return "96", None
                if lot.mode == "SIN_STOCK":
                    return "01", None

                if lot.available < cantidad:
                    return "01", None

                desde = lot.current
                hasta = lot.current + cantidad - 1
                lot.current = hasta + 1

                return "00", {
                    "letra": lot.letra,
                    "desde": f"{desde:08d}",
                    "hasta": f"{hasta:08d}",
                    "cantidad": f"{cantidad:05d}",
                }

        return "01", None


class TTServer(threading.Thread):
    def __init__(self, host: str, port: int, state: SimulatorState, events: Queue):
        super().__init__(daemon=True)
        self.host = host
        self.port = port
        self.state = state
        self.events = events
        self._stop_event = threading.Event()
        self._server_socket: socket.socket | None = None

    def stop(self) -> None:
        self._stop_event.set()
        if self._server_socket is not None:
            try:
                self._server_socket.close()
            except OSError:
                pass

    def run(self) -> None:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
                self._server_socket = server
                server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                server.bind((self.host, self.port))
                server.listen(5)
                server.settimeout(0.5)
                self.events.put(("status", f"Escuchando en {self.host}:{self.port}"))

                while not self._stop_event.is_set():
                    try:
                        conn, addr = server.accept()
                    except socket.timeout:
                        continue
                    except OSError:
                        break

                    with conn:
                        conn.settimeout(2.0)
                        while not self._stop_event.is_set():
                            try:
                                data = conn.recv(4096)
                            except socket.timeout:
                                continue
                            except OSError:
                                break

                            if not data:
                                break

                            parsed = parse_message(data)
                            req109 = parsed.fields[109].value
                            version = req109[0:4]
                            operacion = req109[4:6]
                            nis = req109[6:11]
                            codtt = req109[11:13]
                            cantidad = int(req109[13:18])
                            nodo = req109[18:26].strip()
                            operador = req109[26:31].strip()

                            self.events.put(
                                (
                                    "request",
                                    {
                                        "peer": f"{addr[0]}:{addr[1]}",
                                        "nis": nis,
                                        "codtt": codtt,
                                        "cantidad": f"{cantidad:05d}",
                                        "nodo": nodo,
                                        "operador": operador,
                                        "raw109": req109,
                                    },
                                )
                            )

                            result, payload = self.state.resolve_request(nis, codtt, cantidad)
                            if result == "TIMEOUT":
                                self.events.put(
                                    (
                                        "response",
                                        {
                                            "nis": nis,
                                            "codtt": codtt,
                                            "resultado": "TIMEOUT",
                                            "detalle": "Sin respuesta enviada",
                                        },
                                    )
                                )
                                continue

                            if result == "00" and payload is not None:
                                field_109 = (
                                    f"{version}{operacion}{result}{nis}{codtt}"
                                    f"{payload['letra']}{payload['desde']}{payload['hasta']}{payload['cantidad']}"
                                )
                                detalle = f"{payload['letra']} {payload['desde']}-{payload['hasta']}"
                            else:
                                field_109 = (
                                    f"{version}{operacion}{result}{nis}{codtt}"
                                    f" {'0'*8}{'0'*8}{'0'*5}"
                                ).replace(" ", "")
                                detalle = "Sin stock" if result == "01" else "Error tecnico"

                            response = build_response(parsed, field_109)
                            conn.sendall(response)
                            self.events.put(
                                (
                                    "response",
                                    {
                                        "nis": nis,
                                        "codtt": codtt,
                                        "resultado": result,
                                        "detalle": detalle,
                                        "raw109": field_109,
                                    },
                                )
                            )
        except Exception as exc:
            self.events.put(("error", str(exc)))
        finally:
            self.events.put(("stopped", None))


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("TT Simulador")
        self.root.geometry("1250x760")

        self.state = SimulatorState()
        self.events: Queue = Queue()
        self.server: TTServer | None = None

        self.host_var = tk.StringVar(value="127.0.0.1")
        self.port_var = tk.StringVar(value="9999")
        self.status_var = tk.StringVar(value="Detenido")

        self.nis_var = tk.StringVar()
        self.codtt_var = tk.StringVar()
        self.desde_var = tk.StringVar()
        self.hasta_var = tk.StringVar()
        self.letra_var = tk.StringVar()
        self.mode_var = tk.StringVar(value="OK")

        self._build_ui()
        self.root.after(150, self._pump_events)

    def _build_ui(self) -> None:
        server_frame = ttk.LabelFrame(self.root, text="Listener")
        server_frame.pack(fill="x", padx=10, pady=10)

        ttk.Label(server_frame, text="Host").grid(row=0, column=0, padx=6, pady=6, sticky="w")
        ttk.Entry(server_frame, textvariable=self.host_var, width=18).grid(row=0, column=1, padx=6, pady=6)
        ttk.Label(server_frame, text="Port").grid(row=0, column=2, padx=6, pady=6, sticky="w")
        ttk.Entry(server_frame, textvariable=self.port_var, width=10).grid(row=0, column=3, padx=6, pady=6)
        ttk.Button(server_frame, text="Start", command=self.start_server).grid(row=0, column=4, padx=6, pady=6)
        ttk.Button(server_frame, text="Stop", command=self.stop_server).grid(row=0, column=5, padx=6, pady=6)
        ttk.Label(server_frame, textvariable=self.status_var).grid(row=0, column=6, padx=12, pady=6, sticky="w")

        input_frame = ttk.LabelFrame(self.root, text="Alta de Lote")
        input_frame.pack(fill="x", padx=10, pady=4)

        fields = [
            ("NIS", self.nis_var, 12),
            ("CodTT", self.codtt_var, 8),
            ("Desde", self.desde_var, 12),
            ("Hasta", self.hasta_var, 12),
            ("Letra", self.letra_var, 6),
        ]
        for idx, (label, var, width) in enumerate(fields):
            ttk.Label(input_frame, text=label).grid(row=0, column=idx * 2, padx=6, pady=6, sticky="w")
            ttk.Entry(input_frame, textvariable=var, width=width).grid(row=0, column=idx * 2 + 1, padx=6, pady=6)

        ttk.Label(input_frame, text="Modo").grid(row=0, column=10, padx=6, pady=6, sticky="w")
        ttk.Combobox(
            input_frame,
            textvariable=self.mode_var,
            values=["OK", "SIN_STOCK", "ERROR_TECNICO", "TIMEOUT"],
            width=16,
            state="readonly",
        ).grid(row=0, column=11, padx=6, pady=6)
        ttk.Button(input_frame, text="Agregar", command=self.add_lot).grid(row=0, column=12, padx=8, pady=6)

        stock_frame = ttk.LabelFrame(self.root, text="Stock Simulado")
        stock_frame.pack(fill="both", expand=True, padx=10, pady=6)

        self.stock_tree = ttk.Treeview(
            stock_frame,
            columns=("nis", "codtt", "desde", "hasta", "actual", "disp", "letra", "modo"),
            show="headings",
            height=12,
        )
        headings = [
            ("nis", "NIS"),
            ("codtt", "CodTT"),
            ("desde", "Desde"),
            ("hasta", "Hasta"),
            ("actual", "Actual"),
            ("disp", "Disponible"),
            ("letra", "Letra"),
            ("modo", "Modo"),
        ]
        for column, label in headings:
            self.stock_tree.heading(column, text=label)
            self.stock_tree.column(column, width=110, anchor="center")
        self.stock_tree.pack(fill="both", expand=True, side="left")

        stock_scroll = ttk.Scrollbar(stock_frame, orient="vertical", command=self.stock_tree.yview)
        self.stock_tree.configure(yscroll=stock_scroll.set)
        stock_scroll.pack(fill="y", side="right")

        ttk.Button(self.root, text="Eliminar lote seleccionado", command=self.delete_selected).pack(padx=10, pady=4, anchor="w")

        history_frame = ttk.LabelFrame(self.root, text="Historial")
        history_frame.pack(fill="both", expand=True, padx=10, pady=6)

        self.history_tree = ttk.Treeview(
            history_frame,
            columns=("hora", "tipo", "nis", "codtt", "cantidad", "resultado", "detalle"),
            show="headings",
            height=10,
        )
        for column, label, width in [
            ("hora", "Hora", 90),
            ("tipo", "Tipo", 90),
            ("nis", "NIS", 80),
            ("codtt", "CodTT", 80),
            ("cantidad", "Cantidad", 90),
            ("resultado", "Resultado", 120),
            ("detalle", "Detalle", 600),
        ]:
            self.history_tree.heading(column, text=label)
            self.history_tree.column(column, width=width, anchor="center" if column != "detalle" else "w")
        self.history_tree.pack(fill="both", expand=True)

    def start_server(self) -> None:
        if self.server and self.server.is_alive():
            return
        try:
            port = int(self.port_var.get())
        except ValueError:
            messagebox.showerror("TT Simulador", "Puerto invalido")
            return
        self.server = TTServer(self.host_var.get().strip(), port, self.state, self.events)
        self.server.start()
        self.status_var.set("Iniciando...")

    def stop_server(self) -> None:
        if self.server:
            self.server.stop()
        self.status_var.set("Deteniendo...")

    def add_lot(self) -> None:
        try:
            lot = StockLot(
                nis=self.nis_var.get().strip().zfill(5),
                codtt=self.codtt_var.get().strip().upper(),
                desde=int(self.desde_var.get().strip()),
                hasta=int(self.hasta_var.get().strip()),
                letra=self.letra_var.get().strip().upper()[:1],
                mode=self.mode_var.get().strip(),
            )
        except ValueError:
            messagebox.showerror("TT Simulador", "Datos del lote invalidos")
            return

        if not lot.codtt or not lot.letra or lot.hasta < lot.desde:
            messagebox.showerror("TT Simulador", "Complete correctamente NIS, CodTT, letra y rango")
            return

        self.state.add_lot(lot)
        self._refresh_stock()

    def delete_selected(self) -> None:
        selected = self.stock_tree.selection()
        if not selected:
            return
        index = self.stock_tree.index(selected[0])
        self.state.delete_lot(index)
        self._refresh_stock()

    def _refresh_stock(self) -> None:
        for item in self.stock_tree.get_children():
            self.stock_tree.delete(item)

        for lot in self.state.snapshot():
            self.stock_tree.insert(
                "",
                "end",
                values=(
                    lot.nis,
                    lot.codtt,
                    f"{lot.desde:08d}",
                    f"{lot.hasta:08d}",
                    f"{lot.current:08d}",
                    f"{lot.available:05d}",
                    lot.letra,
                    lot.mode,
                ),
            )

    def _append_history(self, tipo: str, payload: dict[str, str]) -> None:
        now = time.strftime("%H:%M:%S")
        self.history_tree.insert(
            "",
            0,
            values=(
                now,
                tipo,
                payload.get("nis", ""),
                payload.get("codtt", ""),
                payload.get("cantidad", ""),
                payload.get("resultado", ""),
                payload.get("detalle", payload.get("raw109", "")),
            ),
        )

    def _pump_events(self) -> None:
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "status":
                    self.status_var.set(str(payload))
                elif kind == "stopped":
                    self.status_var.set("Detenido")
                elif kind == "error":
                    self.status_var.set(f"Error: {payload}")
                elif kind == "request":
                    self._append_history("REQUEST", payload)
                elif kind == "response":
                    self._append_history("RESPONSE", payload)
                    self._refresh_stock()
        except Empty:
            pass
        finally:
            self.root.after(150, self._pump_events)


def main() -> None:
    root = tk.Tk()
    app = App(root)
    root.protocol("WM_DELETE_WINDOW", lambda: (app.stop_server(), root.destroy()))
    root.mainloop()


if __name__ == "__main__":
    main()
