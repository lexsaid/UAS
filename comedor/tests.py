import shutil
import tempfile
from datetime import datetime, time, timedelta
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.files.storage import FileSystemStorage
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from alumnos.models import Alumno, Compra

from .models import Comida, HorarioPedidos, separar_ingredientes

MEDIA_DE_PRUEBA = tempfile.mkdtemp()


def imagen_de_prueba(nombre='plato.png'):
    buffer = BytesIO()
    Image.new('RGB', (4, 4), 'red').save(buffer, 'PNG')
    return SimpleUploadedFile(nombre, buffer.getvalue(), content_type='image/png')


def crear_comida(nombre='Tacos dorados', precio='45.00'):
    return Comida.objects.create(
        nombre=nombre,
        ingredientes='Tortilla, papa, lechuga',
        precio=Decimal(precio),
        imagen=imagen_de_prueba(),
    )


@override_settings(MEDIA_ROOT=MEDIA_DE_PRUEBA)
class ComedorTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_DE_PRUEBA, ignore_errors=True)

    def setUp(self):
        self.comedor = User.objects.create_user('encargado', password='clave-segura-1', is_staff=True)
        self.cliente = User.objects.create_user('alumno', password='clave-segura-2')

    def entrar(self):
        self.client.force_login(self.comedor)

    # ---------- usuario precreado y login ----------

    def test_migracion_crea_el_usuario_del_comedor(self):
        usuario = User.objects.get(username='comedor')
        self.assertTrue(usuario.is_staff)
        self.assertTrue(usuario.check_password('comedor123'))

    def test_login_del_comedor_entra_al_inicio(self):
        respuesta = self.client.post(reverse('comedor:login'), {
            'username': 'encargado', 'password': 'clave-segura-1',
        })
        self.assertRedirects(respuesta, reverse('comedor:inicio'))

    def test_login_rechaza_a_un_cliente(self):
        respuesta = self.client.post(reverse('comedor:login'), {
            'username': 'alumno', 'password': 'clave-segura-2',
        })
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'no tiene acceso al comedor')
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_login_con_contrasena_incorrecta_muestra_error(self):
        respuesta = self.client.post(reverse('comedor:login'), {
            'username': 'encargado', 'password': 'mala',
        })
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'El nombre o la contraseña no son correctos.')

    def test_login_ignora_next_hacia_otro_sitio(self):
        respuesta = self.client.post(reverse('comedor:login'), {
            'username': 'encargado', 'password': 'clave-segura-1',
            'next': 'https://sitio-malo.example/',
        })
        self.assertRedirects(respuesta, reverse('comedor:inicio'))

    def test_salir_cierra_la_sesion(self):
        self.entrar()
        respuesta = self.client.post(reverse('comedor:salir'))
        self.assertRedirects(respuesta, reverse('comedor:login'))
        self.assertNotIn('_auth_user_id', self.client.session)

    # ---------- protección de vistas ----------

    def test_las_vistas_piden_login(self):
        comida = crear_comida()
        urls = [
            reverse('comedor:inicio'),
            reverse('comedor:lista'),
            reverse('comedor:agregar'),
            reverse('comedor:editar', args=[comida.pk]),
        ]
        for url in urls:
            with self.subTest(url=url):
                respuesta = self.client.get(url)
                self.assertRedirects(
                    respuesta, f"{reverse('comedor:login')}?next={url}",
                )

    def test_un_cliente_con_sesion_no_entra_al_comedor(self):
        self.client.force_login(self.cliente)
        respuesta = self.client.get(reverse('comedor:lista'))
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn(reverse('comedor:login'), respuesta['Location'])

    def test_detalles_pedido_muestran_datos_y_comprobante_privado(self):
        alumno = Alumno.objects.create(
            usuario=self.cliente,
            nombre='Ana',
            apellido_paterno='Pérez',
            correo='ana@example.com',
            matricula='A123',
        )
        alumno.foto = imagen_de_prueba('perfil.png')
        alumno.save()
        contenido = b'comprobante de prueba'
        almacenamiento = FileSystemStorage(location=MEDIA_DE_PRUEBA)
        campo_comprobante = Compra._meta.get_field('comprobante')
        with patch.object(campo_comprobante, 'storage', almacenamiento):
            pedido = Compra.objects.create(
                alumno=alumno,
                alimentos=[{
                    'nombre': 'Tacos dorados',
                    'cantidad': 2,
                    'precio': '45.00',
                    'subtotal': '90.00',
                }],
                total=Decimal('90.00'),
                fecha_servicio=HorarioPedidos().fecha_servicio_actual(),
                comprobante=SimpleUploadedFile(
                    'comprobante.png', contenido, content_type='image/png',
                ),
            )
            self.client.force_login(self.cliente)
            for url in (
                reverse('comedor:detalles_pedido', args=[pedido.pk]),
                reverse('comedor:comprobante_pedido', args=[pedido.pk]),
            ):
                with self.subTest(url=url):
                    self.assertEqual(self.client.get(url).status_code, 302)

            self.entrar()

            detalles = self.client.get(reverse('comedor:detalles_pedido', args=[pedido.pk]))
            self.assertContains(detalles, 'Ana Pérez')
            self.assertContains(detalles, alumno.foto.url)
            self.assertContains(detalles, 'alt="Foto de Ana Pérez"')
            self.assertContains(detalles, 'Tacos dorados')
            self.assertContains(detalles, 'Comprobante de pago')
            self.assertContains(detalles, reverse('comedor:aceptar_pedido', args=[pedido.pk]))
            self.assertContains(detalles, reverse('comedor:rechazar_pedido', args=[pedido.pk]))
            self.assertContains(detalles, 'data-confirm=')
            self.assertContains(
                detalles,
                reverse('comedor:comprobante_pedido', args=[pedido.pk]),
            )

            lista = self.client.get(reverse('comedor:lista_pedidos'))
            self.assertNotContains(lista, reverse('comedor:aceptar_pedido', args=[pedido.pk]))
            self.assertNotContains(lista, reverse('comedor:rechazar_pedido', args=[pedido.pk]))

            comprobante = self.client.get(
                reverse('comedor:comprobante_pedido', args=[pedido.pk]),
            )
            self.assertEqual(comprobante['Content-Type'], 'image/png')
            self.assertEqual(b''.join(comprobante.streaming_content), contenido)

    def test_lista_pedidos_agrupa_por_fecha_de_servicio_y_permite_gestionar_historial(self):
        alumno = Alumno.objects.create(
            usuario=self.cliente,
            nombre='Ana',
            apellido_paterno='Pérez',
            correo='ana-pedidos@example.com',
            matricula='A124',
        )
        fecha_actual = HorarioPedidos().fecha_servicio_actual()
        fecha_pasada = fecha_actual - timedelta(days=1)
        pedido_actual = Compra.objects.create(
            alumno=alumno,
            alimentos=[{'nombre': 'Tacos', 'cantidad': 1, 'precio': '25.00', 'subtotal': '25.00'}],
            total=Decimal('25.00'),
            comprobante='actual.png',
            fecha_servicio=fecha_actual,
        )
        pedido_reciente = Compra.objects.create(
            alumno=alumno,
            alimentos=[{'nombre': 'Quesadilla', 'cantidad': 1, 'precio': '20.00', 'subtotal': '20.00'}],
            total=Decimal('20.00'),
            comprobante='reciente.png',
            fecha_servicio=fecha_actual,
        )
        momento = timezone.now()
        Compra.objects.filter(pk=pedido_actual.pk).update(creada=momento - timedelta(minutes=1))
        Compra.objects.filter(pk=pedido_reciente.pk).update(creada=momento)
        pedido_pasado = Compra.objects.create(
            alumno=alumno,
            alimentos=[{'nombre': 'Sopa', 'cantidad': 1, 'precio': '15.00', 'subtotal': '15.00'}],
            total=Decimal('15.00'),
            comprobante='pasado.png',
            fecha_servicio=fecha_pasada,
        )
        self.entrar()

        actual = self.client.get(reverse('comedor:lista_pedidos'))
        self.assertEqual(actual.context['fecha_consulta'], fecha_actual)
        self.assertTrue(actual.context['es_hoy'])
        self.assertContains(actual, pedido_actual.folio)
        self.assertEqual(
            [pedido.pk for pedido in actual.context['pedidos']],
            [pedido_actual.pk, pedido_reciente.pk],
        )
        self.assertNotContains(actual, pedido_pasado.folio)

        pasado = self.client.get(reverse('comedor:lista_pedidos'), {'fecha': fecha_pasada.isoformat()})
        self.assertFalse(pasado.context['es_hoy'])
        self.assertTrue(pasado.context['puede_gestionar'])
        self.assertContains(pasado, pedido_pasado.folio)
        self.assertNotContains(pasado, pedido_actual.folio)

        detalles = self.client.get(reverse('comedor:detalles_pedido', args=[pedido_pasado.pk]))
        self.assertContains(detalles, reverse('comedor:aceptar_pedido', args=[pedido_pasado.pk]))
        self.assertContains(detalles, reverse('comedor:rechazar_pedido', args=[pedido_pasado.pk]))
        respuesta = self.client.post(reverse('comedor:aceptar_pedido', args=[pedido_pasado.pk]))
        self.assertRedirects(
            respuesta,
            f"{reverse('comedor:lista_pedidos')}?fecha={fecha_pasada.isoformat()}",
        )
        pedido_pasado.refresh_from_db()
        self.assertEqual(pedido_pasado.estado_aceptacion, 'aceptado')

        pedido_pasado_cancelacion = Compra.objects.create(
            alumno=alumno,
            alimentos=[{'nombre': 'Sándwich', 'cantidad': 1, 'precio': '20.00', 'subtotal': '20.00'}],
            total=Decimal('20.00'),
            comprobante='pasado-cancelacion.png',
            fecha_servicio=fecha_pasada,
        )
        respuesta = self.client.post(
            reverse('comedor:rechazar_pedido', args=[pedido_pasado_cancelacion.pk]),
            {'razon_rechazo': 'Pedido duplicado.'},
        )
        self.assertRedirects(
            respuesta,
            f"{reverse('comedor:lista_pedidos')}?fecha={fecha_pasada.isoformat()}",
        )
        pedido_pasado_cancelacion.refresh_from_db()
        self.assertEqual(pedido_pasado_cancelacion.estado_aceptacion, 'rechazado')
        self.assertEqual(pedido_pasado_cancelacion.razon_rechazo, 'Pedido duplicado.')

        pedido_futuro = Compra.objects.create(
            alumno=alumno,
            alimentos=[{'nombre': 'Ensalada', 'cantidad': 1, 'precio': '30.00', 'subtotal': '30.00'}],
            total=Decimal('30.00'),
            comprobante='futuro.png',
            fecha_servicio=fecha_actual + timedelta(days=1),
        )
        detalles_futuro = self.client.get(
            reverse('comedor:detalles_pedido', args=[pedido_futuro.pk]),
        )
        self.assertNotContains(
            detalles_futuro,
            reverse('comedor:aceptar_pedido', args=[pedido_futuro.pk]),
        )
        respuesta = self.client.post(reverse('comedor:aceptar_pedido', args=[pedido_futuro.pk]))
        self.assertRedirects(
            respuesta,
            f"{reverse('comedor:lista_pedidos')}?fecha={pedido_futuro.fecha_servicio.isoformat()}",
        )
        pedido_futuro.refresh_from_db()
        self.assertEqual(pedido_futuro.estado_aceptacion, 'pendiente')
    def test_generar_pdf_pedidos_reglas_de_negocio_y_paginacion(self):
        alumno_con_foto = Alumno.objects.create(
            usuario=self.cliente,
            nombre='Carlos',
            apellido_paterno='Gómez',
            apellido_materno='López',
            correo='carlos@example.com',
            matricula='A200',
            foto=imagen_de_prueba('avatar.png'),
        )
        otro_user = User.objects.create_user('alumno2', password='clave-segura-2')
        alumno_sin_foto = Alumno.objects.create(
            usuario=otro_user,
            nombre='Elena',
            apellido_paterno='Ruiz',
            correo='elena@example.com',
            matricula='A201',
        )
        fecha_actual = HorarioPedidos().fecha_servicio_actual()
        fecha_pasada = fecha_actual - timedelta(days=2)

        # 1. El historial conserva la opción de generar PDF para los pedidos aceptados
        Compra.objects.create(
            alumno=alumno_con_foto,
            alimentos=[{'nombre': 'Enchiladas', 'cantidad': 1, 'precio': '40.00', 'subtotal': '40.00'}],
            total=Decimal('40.00'),
            comprobante='pasado_aceptado.png',
            fecha_servicio=fecha_pasada,
            estado_aceptacion='aceptado',
        )
        self.entrar()
        vista_pasada = self.client.get(reverse('comedor:lista_pedidos'), {'fecha': fecha_pasada.isoformat()})
        self.assertContains(
            vista_pasada,
            f'href="{reverse("comedor:generar_pdf_pedidos")}?fecha={fecha_pasada.isoformat()}"',
        )

        pdf_pasado = self.client.get(
            reverse('comedor:generar_pdf_pedidos'),
            {'fecha': fecha_pasada.isoformat()},
        )
        self.assertEqual(pdf_pasado.status_code, 200)
        self.assertEqual(pdf_pasado['Content-Type'], 'application/pdf')
        self.assertIn(f'lonches_{fecha_pasada.isoformat()}.pdf', pdf_pasado['Content-Disposition'])

        fecha_futura = fecha_actual + timedelta(days=1)
        vista_futura = self.client.get(
            reverse('comedor:lista_pedidos'),
            {'fecha': fecha_futura.isoformat()},
        )
        self.assertContains(vista_futura, 'disabled')
        pdf_futuro = self.client.get(
            reverse('comedor:generar_pdf_pedidos'),
            {'fecha': fecha_futura.isoformat()},
            follow=True,
        )
        self.assertContains(pdf_futuro, 'No se puede generar el PDF para una tanda futura.')

        # 2. Día actual sin pedidos aceptados (solo pendientes y rechazados) muestra aviso
        Compra.objects.create(
            alumno=alumno_con_foto,
            alimentos=[{'nombre': 'Torta', 'cantidad': 1, 'precio': '35.00', 'subtotal': '35.00'}],
            total=Decimal('35.00'),
            comprobante='pendiente.png',
            fecha_servicio=fecha_actual,
            estado_aceptacion='pendiente',
        )
        Compra.objects.create(
            alumno=alumno_sin_foto,
            alimentos=[{'nombre': 'Quesadilla', 'cantidad': 2, 'precio': '20.00', 'subtotal': '40.00'}],
            total=Decimal('40.00'),
            comprobante='rechazado.png',
            fecha_servicio=fecha_actual,
            estado_aceptacion='rechazado',
        )
        sin_aceptados = self.client.get(reverse('comedor:generar_pdf_pedidos'), follow=True)
        self.assertContains(sin_aceptados, 'No hay pedidos aceptados para generar el PDF en esta fecha.')

        # 3. Día actual con 7 pedidos aceptados genera PDF multipágina (6 por página -> 2 páginas)
        for i in range(7):
            Compra.objects.create(
                alumno=alumno_con_foto if i % 2 == 0 else alumno_sin_foto,
                alimentos=[{'nombre': f'Platillo {i + 1}', 'cantidad': (i % 3) + 1, 'precio': '30.00', 'subtotal': '30.00'}],
                total=Decimal('30.00'),
                comprobante=f'aceptado_{i}.png',
                fecha_servicio=fecha_actual,
                estado_aceptacion='aceptado',
            )

        respuesta_pdf = self.client.get(reverse('comedor:generar_pdf_pedidos'))
        self.assertEqual(respuesta_pdf.status_code, 200)
        self.assertEqual(respuesta_pdf['Content-Type'], 'application/pdf')
        self.assertTrue(respuesta_pdf.content.startswith(b'%PDF-'))
        self.assertIn(b'/Count 2', respuesta_pdf.content)

    def test_eliminar_solo_acepta_post(self):
        comida = crear_comida()
        self.entrar()
        respuesta = self.client.get(reverse('comedor:eliminar', args=[comida.pk]))
        self.assertEqual(respuesta.status_code, 405)
        self.assertTrue(Comida.objects.filter(pk=comida.pk).exists())

    # ---------- menú ----------

    def test_inicio_cuenta_todas_las_comidas_guardadas(self):
        crear_comida('Enchiladas')
        crear_comida('Pozole')
        self.entrar()
        respuesta = self.client.get(reverse('comedor:inicio'))
        self.assertEqual(respuesta.context['total_comidas'], 2)

    def test_lista_muestra_todas_las_comidas_sin_importar_fecha_de_consulta(self):
        crear_comida('Enchiladas')
        crear_comida('Pozole')
        self.entrar()

        respuesta = self.client.get(reverse('comedor:lista'), {'fecha': '2050-01-01'})
        self.assertContains(respuesta, 'Enchiladas')
        self.assertContains(respuesta, 'Pozole')

    def test_lista_vacia_invita_a_agregar(self):
        self.entrar()
        respuesta = self.client.get(reverse('comedor:lista'))
        self.assertContains(respuesta, 'Todavía no hay comidas guardadas en el menú.')

    def test_agregar_comida_con_foto(self):
        self.entrar()
        respuesta = self.client.post(reverse('comedor:agregar'), {
            'nombre': 'Tacos dorados',
            'ingredientes': 'Tortilla, papa, lechuga',
            'precio': '45.50',
            'imagen': imagen_de_prueba(),
        })
        self.assertRedirects(respuesta, reverse('comedor:lista'))
        comida = Comida.objects.get()
        self.assertEqual(comida.nombre, 'Tacos dorados')
        self.assertEqual(comida.precio, Decimal('45.50'))
        self.assertTrue(comida.imagen.name.startswith('comidas/'))

    def test_agregar_rechaza_precio_cero_y_falta_de_foto(self):
        self.entrar()
        respuesta = self.client.post(reverse('comedor:agregar'), {
            'nombre': 'Sopa', 'ingredientes': 'Fideo', 'precio': '0',
        })
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn('precio', respuesta.context['form'].errors)
        self.assertIn('imagen', respuesta.context['form'].errors)
        self.assertEqual(Comida.objects.count(), 0)

    def test_formulario_no_pide_un_dia_para_agregar_comida(self):
        self.entrar()
        respuesta = self.client.get(reverse('comedor:agregar'))
        self.assertNotIn('fecha', respuesta.context['form'].fields)

    def test_editar_comida_sin_cambiar_la_foto(self):
        comida = crear_comida()
        foto = comida.imagen.name
        self.entrar()
        respuesta = self.client.post(reverse('comedor:editar', args=[comida.pk]), {
            'nombre': 'Tacos de papa',
            'ingredientes': comida.ingredientes,
            'precio': '50.00',
        })
        self.assertEqual(respuesta.status_code, 302)
        comida.refresh_from_db()
        self.assertEqual(comida.nombre, 'Tacos de papa')
        self.assertEqual(comida.precio, Decimal('50.00'))
        self.assertEqual(comida.imagen.name, foto)

    def test_eliminar_borra_la_comida_y_su_foto(self):
        comida = crear_comida()
        ruta = comida.imagen.path
        self.entrar()
        respuesta = self.client.post(reverse('comedor:eliminar', args=[comida.pk]))
        self.assertEqual(respuesta.status_code, 302)
        self.assertFalse(Comida.objects.filter(pk=comida.pk).exists())
        with self.assertRaises(FileNotFoundError):
            open(ruta, 'rb')

    # ---------- ingredientes uno por uno ----------

    def datos_de_comida(self, **cambios):
        datos = {
            'nombre': 'Tacos dorados',
            'ingredientes': 'Tortilla\nPapa',
            'precio': '45.00',
            'imagen': imagen_de_prueba(),
        }
        datos.update(cambios)
        return datos

    def test_separar_ingredientes_limpia_y_quita_repetidos(self):
        self.assertEqual(
            separar_ingredientes('Tortilla,  pollo\n\nCrema , tortilla ,, '),
            ['Tortilla', 'pollo', 'Crema'],
        )
        self.assertEqual(separar_ingredientes(''), [])
        self.assertEqual(separar_ingredientes(None), [])

    def test_ingredientes_lista_de_la_comida(self):
        comida = crear_comida()
        self.assertEqual(comida.ingredientes_lista, ['Tortilla', 'papa', 'lechuga'])

    def test_agregar_guarda_los_ingredientes_uno_por_linea(self):
        self.entrar()
        self.client.post(reverse('comedor:agregar'), self.datos_de_comida(
            ingredientes='Tortilla, pollo\n  Crema  \ntortilla',
        ))
        self.assertEqual(Comida.objects.get().ingredientes, 'Tortilla\npollo\nCrema')

    def test_agregar_exige_al_menos_un_ingrediente(self):
        self.entrar()
        for vacio in ['', ' , \n , ']:
            with self.subTest(ingredientes=vacio):
                respuesta = self.client.post(
                    reverse('comedor:agregar'), self.datos_de_comida(ingredientes=vacio),
                )
                self.assertEqual(respuesta.status_code, 200)
                self.assertEqual(
                    respuesta.context['form'].errors['ingredientes'],
                    ['Agrega al menos un ingrediente.'],
                )
        self.assertEqual(Comida.objects.count(), 0)

    def test_agregar_rechaza_ingredientes_demasiado_largos_o_muchos(self):
        self.entrar()
        largo = self.client.post(
            reverse('comedor:agregar'), self.datos_de_comida(ingredientes='a' * 61),
        )
        self.assertIn('ingredientes', largo.context['form'].errors)

        muchos = self.client.post(
            reverse('comedor:agregar'),
            self.datos_de_comida(ingredientes='\n'.join(f'ingrediente {i}' for i in range(31))),
        )
        self.assertIn('ingredientes', muchos.context['form'].errors)

    def test_lista_muestra_los_ingredientes_como_etiquetas(self):
        crear_comida()
        self.entrar()
        respuesta = self.client.get(reverse('comedor:lista'))
        self.assertContains(respuesta, '<li class="chip">Tortilla</li>', html=True)

    def test_lista_resume_cuando_hay_mas_de_cinco_ingredientes(self):
        comida = crear_comida()
        comida.ingredientes = '\n'.join(f'ing{i}' for i in range(8))
        comida.save()
        self.entrar()
        respuesta = self.client.get(reverse('comedor:lista'))
        self.assertContains(respuesta, '+3 más')
        self.assertNotContains(respuesta, 'ing5')

    def test_el_formulario_carga_los_ingredientes_al_editar(self):
        comida = crear_comida()
        self.entrar()
        respuesta = self.client.get(reverse('comedor:editar', args=[comida.pk]))
        self.assertContains(respuesta, 'Tortilla, papa, lechuga')

    def test_lista_no_muestra_selector_de_dia(self):
        self.entrar()
        respuesta = self.client.get(reverse('comedor:lista'))
        self.assertNotContains(respuesta, 'data-fecha-auto')
        self.assertNotContains(respuesta, 'Día anterior')

class ConfiguracionHorarioTests(TestCase):
    def setUp(self):
        from .models import HorarioPedidos
        self.modelo = HorarioPedidos
        self.url = reverse('comedor:configuracion')
        self.encargado = User.objects.create_user('horario-encargado', is_staff=True)
        self.alumno = User.objects.create_user('horario-alumno')

    def test_acceso_solo_comedor_y_csrf(self):
        from django.test import Client
        for usuario in (None, self.alumno):
            if usuario:
                self.client.force_login(usuario)
            for metodo in (self.client.get, self.client.post):
                self.assertEqual(metodo(self.url, {'hora_inicio': '16:00', 'hora_fin': '04:00'}).status_code, 302)
            self.assertFalse(self.modelo.objects.exists())
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.encargado)
        self.assertEqual(cliente.post(self.url, {'hora_inicio': '16:00', 'hora_fin': '04:00'}).status_code, 403)

    def test_valores_iniciales_y_enlace_solo_en_menu(self):
        self.client.force_login(self.encargado)
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, 'value="15:00"')
        self.assertContains(respuesta, 'value="03:00"')
        self.assertFalse(self.modelo.objects.exists())
        self.assertContains(self.client.get(reverse('comedor:inicio')), 'href="' + self.url + '"', count=1)

    def test_guardar_actualizar_y_mostrar_en_alumnos(self):
        from datetime import time
        from alumnos.models import Alumno
        Alumno.objects.create(usuario=self.alumno, nombre='Vista', apellido_paterno='Horario', correo='horario@example.test', matricula='12345678')
        self.client.force_login(self.encargado)
        for inicio, fin in (('16:30', '02:45'), ('14:00', '04:00')):
            self.assertRedirects(self.client.post(self.url, {'hora_inicio': inicio, 'hora_fin': fin}), self.url)
            self.assertEqual(self.modelo.objects.count(), 1)
            horario = self.modelo.objects.get()
            self.assertEqual(horario.hora_inicio, time.fromisoformat(inicio))
            self.assertEqual(horario.hora_fin, time.fromisoformat(fin))
            self.client.force_login(self.alumno)
            respuesta = self.client.get(reverse('alumnos:inicio'))
            self.assertEqual(respuesta.context['horario'].hora_inicio, horario.hora_inicio)
            self.assertContains(respuesta, 'Del día siguiente')
            self.client.force_login(self.encargado)

    def test_errores_no_modifican_horario(self):
        from datetime import time
        self.modelo.objects.create()
        self.client.force_login(self.encargado)
        for inicio, fin in (
            ('', '03:00'), ('25:00', '03:00'), ('15:00', ''),
            ('15:00', '15:00'), ('15:00', 'abc'), ('13:59', '03:00'),
            ('15:00', '04:01'), ('14:00', '15:00'),
        ):
            respuesta = self.client.post(self.url, {'hora_inicio': inicio, 'hora_fin': fin})
            self.assertEqual(respuesta.status_code, 200)
            self.assertTrue(respuesta.context['form'].errors)
            self.assertEqual(self.modelo.objects.get().hora_inicio, time(15))
            self.assertEqual(self.modelo.objects.get().hora_fin, time(3))

    def test_limites_horario_nocturno_y_fecha_de_servicio(self):
        horario = self.modelo(hora_inicio=time(14), hora_fin=time(4))
        for hora, esperado in (
            (time(13, 59), False), (time(14), True), (time(23, 59), True),
            (time(0), True), (time(3, 59), True), (time(4), False),
        ):
            with self.subTest(hora=hora):
                self.assertEqual(horario.permite_registro(hora), esperado)
        self.assertFalse(horario.permite_registro(time(9)))
        instantes = (
            (datetime(2026, 11, 15, 14), time(14), datetime(2026, 11, 16)),
            (datetime(2026, 11, 15, 23, 59), time(23, 59), datetime(2026, 11, 16)),
            (datetime(2026, 11, 16, 3, 59), time(3, 59), datetime(2026, 11, 16)),
        )
        for fecha_hora, hora, fecha_esperada in instantes:
            instante = timezone.make_aware(fecha_hora)
            with self.subTest(instante=instante):
                self.assertEqual(horario.fecha_servicio_pedido(instante), fecha_esperada.date())
                self.assertEqual(horario.fecha_servicio_actual(instante), fecha_esperada.date())
        siguiente_apertura = timezone.make_aware(datetime(2026, 11, 16, 14))
        self.assertEqual(horario.fecha_servicio_actual(siguiente_apertura), datetime(2026, 11, 17).date())
        with self.assertRaises(ValueError):
            horario.fecha_servicio_pedido(timezone.make_aware(datetime(2026, 11, 16, 4)))


@override_settings(MEDIA_ROOT=MEDIA_DE_PRUEBA)
class CategoriasYEntregasTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_DE_PRUEBA, ignore_errors=True)

    def setUp(self):
        self.comedor = User.objects.create_user('encargado-cat', password='clave-segura-1', is_staff=True)
        self.cliente = User.objects.create_user('alumno-cat', password='clave-segura-2')
        self.alumno = Alumno.objects.create(
            usuario=self.cliente,
            nombre='Luis',
            apellido_paterno='Vega',
            correo='luis@example.com',
            matricula='00998877',
        )

    def test_logos_cafeteria_en_login_y_inicio_comedor(self):
        login_resp = self.client.get(reverse('comedor:login'))
        self.assertContains(login_resp, 'img/cafeteria-logo.png')
        self.client.force_login(self.comedor)
        inicio_resp = self.client.get(reverse('comedor:inicio'))
        self.assertContains(inicio_resp, 'img/cafeteria-logo.png')
        self.assertNotContains(inicio_resp, 'Ver pedidos aceptados')

    def test_categorias_comidas_y_bebidas_en_comedor(self):
        self.client.force_login(self.comedor)
        self.client.post(reverse('comedor:agregar'), {
            'nombre': 'Gorditas',
            'categoria': Comida.CATEGORIA_COMIDA,
            'ingredientes': 'Masa, frijoles',
            'precio': '25.00',
            'imagen': imagen_de_prueba('gorditas.png'),
        })
        self.client.post(reverse('comedor:agregar'), {
            'nombre': 'Frappe',
            'categoria': Comida.CATEGORIA_BEBIDA,
            'ingredientes': 'Café, leche, hielo',
            'precio': '45.00',
            'imagen': imagen_de_prueba('frappe.png'),
        })

        todas = self.client.get(reverse('comedor:lista'))
        self.assertContains(todas, 'Gorditas')
        self.assertContains(todas, 'Frappe')
        self.assertContains(todas, 'Comidas')
        self.assertContains(todas, 'Bebidas')

        solo_comidas = self.client.get(reverse('comedor:lista'), {'categoria': 'comida'})
        self.assertContains(solo_comidas, 'Gorditas')
        self.assertNotContains(solo_comidas, 'Frappe')

        solo_bebidas = self.client.get(reverse('comedor:lista'), {'categoria': 'bebida'})
        self.assertContains(solo_bebidas, 'Frappe')
        self.assertNotContains(solo_bebidas, 'Gorditas')

    def test_pedidos_aceptados_y_categorias_entrega(self):
        fecha_actual = HorarioPedidos().fecha_servicio_actual()
        fecha_pasada = fecha_actual - timedelta(days=1)

        aceptado = Compra.objects.create(
            alumno=self.alumno,
            alimentos=[{'nombre': 'Burrito', 'cantidad': 1, 'precio': '25.00', 'subtotal': '25.00'}],
            total=Decimal('25.00'),
            comprobante='aceptado.png',
            fecha_servicio=fecha_actual,
            estado_aceptacion='aceptado',
        )
        pendiente = Compra.objects.create(
            alumno=self.alumno,
            alimentos=[{'nombre': 'Pizza', 'cantidad': 1, 'precio': '25.00', 'subtotal': '25.00'}],
            total=Decimal('25.00'),
            comprobante='pendiente.png',
            fecha_servicio=fecha_actual,
            estado_aceptacion='pendiente',
        )
        pasado = Compra.objects.create(
            alumno=self.alumno,
            alimentos=[{'nombre': 'Mollete', 'cantidad': 1, 'precio': '25.00', 'subtotal': '25.00'}],
            total=Decimal('25.00'),
            comprobante='pasado.png',
            fecha_servicio=fecha_pasada,
            estado_aceptacion='aceptado',
        )

        # Requiere sesión de comedor
        self.assertEqual(self.client.get(reverse('comedor:pedidos_aceptados')).status_code, 302)
        self.client.force_login(self.cliente)
        self.assertEqual(self.client.get(reverse('comedor:pedidos_aceptados')).status_code, 302)

        self.client.force_login(self.comedor)

        # Botón "Ver pedidos aceptados" junto a "Generar pdf" en lista_pedidos
        lista = self.client.get(reverse('comedor:lista_pedidos'))
        self.assertContains(lista, 'Ver pedidos aceptados')
        self.assertContains(lista, reverse('comedor:pedidos_aceptados'))

        # Vista de pedidos aceptados solo muestra aceptados del día y los separa en Sin entregar / Entregado
        vista = self.client.get(reverse('comedor:pedidos_aceptados'))
        self.assertContains(vista, aceptado.folio)
        self.assertNotContains(vista, pendiente.folio)
        self.assertContains(vista, 'Sin entregar')
        self.assertContains(vista, 'Entregado')
        self.assertEqual(len(vista.context['sin_entregar']), 1)
        self.assertEqual(len(vista.context['entregados']), 0)

        # Marcar como entregado sin firma debe fallar
        resp_sin_firma = self.client.post(
            reverse('comedor:cambiar_estado_entrega', args=[aceptado.pk]),
            {'entregado': '1'},
        )
        self.assertRedirects(
            resp_sin_firma,
            f"{reverse('comedor:pedidos_aceptados')}?fecha={fecha_actual.isoformat()}",
        )
        aceptado.refresh_from_db()
        self.assertFalse(aceptado.entregado)

        # Marcar como entregado adjuntando firma
        resp_entregar = self.client.post(
            reverse('comedor:cambiar_estado_entrega', args=[aceptado.pk]),
            {'entregado': '1', 'firma': imagen_de_prueba('firma.png')},
        )
        self.assertRedirects(
            resp_entregar,
            f"{reverse('comedor:pedidos_aceptados')}?fecha={fecha_actual.isoformat()}",
        )
        aceptado.refresh_from_db()
        self.assertTrue(aceptado.entregado)
        self.assertTrue(bool(aceptado.firma_entrega))

        # El PDF generado con firma incluida responde correctamente
        resp_pdf = self.client.get(reverse('comedor:generar_pdf_pedidos'))
        self.assertEqual(resp_pdf.status_code, 200)
        self.assertEqual(resp_pdf['Content-Type'], 'application/pdf')
        self.assertTrue(resp_pdf.content.startswith(b'%PDF'))

        # Filtrar por entregados y sin entregar
        solo_entregados = self.client.get(reverse('comedor:pedidos_aceptados'), {'estado': 'entregado'})
        self.assertContains(solo_entregados, aceptado.folio)
        solo_sin = self.client.get(reverse('comedor:pedidos_aceptados'), {'estado': 'sin_entregar'})
        self.assertNotContains(solo_sin, aceptado.folio)

        # Búsqueda por texto en la lista y filtro por apellido en pedidos aceptados
        otro_user = User.objects.create_user('alumno-otro', password='clave-segura-3')
        otro_alumno = Alumno.objects.create(
            usuario=otro_user,
            nombre='Ana',
            apellido_paterno='Mendoza',
            correo='ana@example.com',
            matricula='11223344',
        )
        otro_aceptado = Compra.objects.create(
            alumno=otro_alumno,
            alimentos=[{'nombre': 'Gordita', 'cantidad': 1, 'precio': '25.00', 'subtotal': '25.00'}],
            total=Decimal('25.00'),
            comprobante='otro.png',
            fecha_servicio=fecha_actual,
            estado_aceptacion='aceptado',
        )

        busq_lista = self.client.get(reverse('comedor:lista_pedidos'), {'q': 'Mendoza'})
        self.assertContains(busq_lista, otro_aceptado.folio)
        self.assertNotContains(busq_lista, aceptado.folio)
        self.assertNotContains(busq_lista, 'name="apellido"')

        filtro_ap_aceptados = self.client.get(reverse('comedor:pedidos_aceptados'), {'apellido': 'Vega'})
        self.assertContains(filtro_ap_aceptados, aceptado.folio)
        self.assertNotContains(filtro_ap_aceptados, otro_aceptado.folio)

        # Revertir a sin entregar limpia también la firma
        self.client.post(reverse('comedor:cambiar_estado_entrega', args=[aceptado.pk]), {'entregado': '0'})
        aceptado.refresh_from_db()
        self.assertFalse(aceptado.entregado)
        self.assertFalse(bool(aceptado.firma_entrega))

        # No permite cambiar pedidos pendientes; los históricos sí se pueden entregar
        self.client.post(reverse('comedor:cambiar_estado_entrega', args=[pendiente.pk]), {'entregado': '1'})
        pendiente.refresh_from_db()
        self.assertFalse(pendiente.entregado)

        historial = self.client.get(
            reverse('comedor:pedidos_aceptados'),
            {'fecha': fecha_pasada.isoformat()},
        )
        self.assertContains(historial, f'name="entregado" value="1"')
        respuesta_historial = self.client.post(
            reverse('comedor:cambiar_estado_entrega', args=[pasado.pk]),
            {'entregado': '1', 'firma': imagen_de_prueba('firma-pasado.png')},
        )
        self.assertRedirects(
            respuesta_historial,
            f"{reverse('comedor:pedidos_aceptados')}?fecha={fecha_pasada.isoformat()}",
        )
        pasado.refresh_from_db()
        self.assertTrue(pasado.entregado)
