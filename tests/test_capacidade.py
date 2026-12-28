import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from scripts import capacidade as cap


class Capacidade(unittest.TestCase):
    no = "labnode"
    argv = ["--node", no, "--storage", "pool-x", "--memory-mib", "2048", "--disk-gib", "48"]

    def setUp(self):
        self.pool = dict(vg_name="vg", lv_name="pool", lv_size=str(240 * cap.GIB),
                         data_percent="30.00", metadata_percent="7.42")
        self.cfg = dict(type="lvmthin", vgname="vg", thinpool="pool")

    def test_reservas_genericas(self):
        vm = dict(node=self.no, type="qemu", maxmem=1024 * cap.MIB)
        recursos = [vm, vm | {"template": "1"}, vm | {"node": "outro"},
                    vm | {"type": "lxc", "status": "stopped", "maxmem": 100 * cap.MIB + 1}]
        self.assertEqual(cap.reservas(recursos, self.no), 1125)
        self.assertEqual(cap.reservas([], self.no), 0)

    def test_dados_incompletos(self):
        for vm in [dict(type="lxc", maxmem=0), dict(type="desconhecido", maxmem=123)]:
            with self.assertRaises(ValueError):
                cap.reservas([vm | {"node": self.no}], self.no)

    def test_identifica_storage_e_projecao(self):
        volumes = [self.pool | {"lv_name": "outro"}, self.pool]
        self.assertEqual(cap.dados_pool(self.cfg, volumes, 48), (30, 7.42, 50))

    def test_leitura_independente_do_idioma_do_no(self):
        with patch.dict("os.environ", LC_ALL="pt_BR.UTF-8"), patch("subprocess.run") as comando:
            comando.return_value.stdout = '{"data_percent":"7.42"}'
            self.assertEqual(cap.consultar("lvs"), {"data_percent": "7.42"})
            self.assertEqual(comando.call_args.kwargs["env"]["LC_ALL"], "C")

    def test_recusa_medidas_ambiguas(self):
        for volumes in ([], [self.pool | {"metadata_percent": ""}],
                        [self.pool | {"data_percent": "NaN"}], [self.pool, self.pool]):
            with self.assertRaises(ValueError):
                cap.dados_pool(self.cfg, volumes, 48)

    def test_memoria_limites_e_metadados(self):
        for livre, meta, projecao, codigo in [(8000, 4, 79, 0), (2559, 4, 79, 1),
                                              (8000, 80, 50, 1), (8000, 20, 80, 1)]:
            dados = (8192, 3584, livre, (30, meta, projecao))
            with self.subTest(dados=dados), patch.object(cap, "medir", return_value=dados), \
                    redirect_stdout(io.StringIO()):
                self.assertEqual(cap.main(self.argv), codigo)

    def test_salvaguarda_do_no(self):
        with patch("socket.gethostname", return_value="outro"), patch.object(cap, "consultar") as consulta, \
                redirect_stderr(io.StringIO()):
            self.assertEqual(cap.main(self.argv), 2)
            consulta.assert_not_called()

    def test_coleta_local_sem_escritas(self):
        memoria = "MemTotal: 8388608 kB\nMemAvailable: 3145728 kB\n"
        respostas = [[], self.cfg, {"report": [{"lv": [self.pool]}]}]
        with patch("socket.gethostname", return_value=self.no + ".invalid"), \
                patch("pathlib.Path.is_dir", return_value=True), \
                patch("pathlib.Path.read_text", return_value=memoria), \
                patch.object(cap, "consultar", side_effect=respostas) as consulta:
            self.assertEqual(cap.medir(self.no, "pool-x", 48), (8192, 0, 3072, (30, 7.42, 50)))
            self.assertEqual([c.args[:2] for c in consulta.call_args_list],
                             [("pvesh", "get"), ("pvesh", "get"), ("lvs", "--reportformat")])
            self.assertIn("/storage/pool-x", consulta.call_args_list[1].args)


if __name__ == "__main__":
    unittest.main()
