import base64
import mimetypes
from datetime import date
from io import BytesIO
from urllib.parse import urlencode
from urllib.request import urlopen

from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import user_passes_test
from django.http import FileResponse, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from PIL import Image, ImageDraw, ImageOps
from reportlab.lib import colors
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfgen import canvas

from .forms import ComidaForm, HorarioPedidosForm, LoginComedorForm
from .models import Comida, HorarioPedidos

from alumnos.models import Compra

def es_comedor(user):
    return user.is_authenticated and user.is_staff


# Todas las vistas del comedor (menos el login) pasan por aquí.
comedor_requerido = user_passes_test(es_comedor, login_url='comedor:login')


def _url_lista():
    return reverse('comedor:lista')


def login_comedor(request):
    if es_comedor(request.user):
        return redirect('comedor:inicio')

    form = LoginComedorForm(request, data=request.POST or None)
    if request.method == 'POST' and form.is_valid():
        login(request, form.get_user())
        destino = request.POST.get('next', '')
        if url_has_allowed_host_and_scheme(destino, allowed_hosts={request.get_host()}):
            return redirect(destino)
        return redirect('comedor:inicio')

    return render(request, 'comedor/login.html', {
        'form': form,
        'next': request.GET.get('next', ''),
    })


@require_POST
def salir(request):
    logout(request)
    return redirect('comedor:login')


@comedor_requerido
def inicio(request):
    return render(request, 'comedor/inicio.html', {
        'total_comidas': Comida.objects.count(),
        'total_platos': Comida.objects.filter(categoria=Comida.CATEGORIA_COMIDA).count(),
        'total_bebidas': Comida.objects.filter(categoria=Comida.CATEGORIA_BEBIDA).count(),
    })


@comedor_requerido
def configurar_horario_pedidos(request):
    horario = HorarioPedidos.objects.filter(pk=1).first() or HorarioPedidos()
    form = HorarioPedidosForm(request.POST if request.method == 'POST' else None, instance=horario)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Horario de pedidos guardado.')
        return redirect('comedor:configuracion')
    return render(request, 'comedor/configuracion.html', {'form': form})


@comedor_requerido
def lista(request):
    categoria = request.GET.get('categoria', '')
    if categoria not in (Comida.CATEGORIA_COMIDA, Comida.CATEGORIA_BEBIDA):
        categoria = ''
    todas = list(Comida.objects.all())
    platos = [c for c in todas if c.categoria == Comida.CATEGORIA_COMIDA]
    bebidas = [c for c in todas if c.categoria == Comida.CATEGORIA_BEBIDA]
    comidas_filtradas = platos if categoria == Comida.CATEGORIA_COMIDA else (bebidas if categoria == Comida.CATEGORIA_BEBIDA else todas)
    return render(request, 'comedor/lista.html', {
        'comidas': comidas_filtradas,
        'platos': platos,
        'bebidas': bebidas,
        'categoria_activa': categoria,
        'total_todas': len(todas),
    })


@comedor_requerido
def agregar(request):
    if request.method == 'POST':
        form = ComidaForm(request.POST, request.FILES)
        if form.is_valid():
            form.save()
            messages.success(request, 'Producto guardado en el menú.')
            return redirect(_url_lista())
    else:
        categoria_inicial = request.GET.get('categoria')
        initial = {'categoria': categoria_inicial} if categoria_inicial in (Comida.CATEGORIA_COMIDA, Comida.CATEGORIA_BEBIDA) else None
        form = ComidaForm(initial=initial)

    return render(request, 'comedor/form.html', {
        'form': form,
        'titulo': 'Agregar al menú',
        'volver': _url_lista(),
    })


@comedor_requerido
def editar(request, pk):
    comida = get_object_or_404(Comida, pk=pk)
    if request.method == 'POST':
        form = ComidaForm(request.POST, request.FILES, instance=comida)
        if form.is_valid():
            form.save()
            messages.success(request, 'Comida guardada.')
            return redirect(_url_lista())
    else:
        form = ComidaForm(instance=comida)

    return render(request, 'comedor/form.html', {
        'form': form,
        'comida': comida,
        'titulo': 'Editar comida',
        'volver': _url_lista(),
    })


@comedor_requerido
@require_POST
def eliminar(request, pk):
    comida = get_object_or_404(Comida, pk=pk)
    comida.imagen.delete(save=False)  # borra también la foto del disco
    comida.delete()
    messages.success(request, 'Comida eliminada.')
    return redirect(_url_lista())

def _obtener_fecha_consulta(request):
    horario = HorarioPedidos.objects.filter(pk=1).first() or HorarioPedidos()
    hoy = horario.fecha_servicio_actual()
    fecha_str = request.GET.get('fecha')
    fecha_valida = True

    if fecha_str:
        try:
            fecha_consulta = date.fromisoformat(fecha_str)
        except ValueError:
            fecha_consulta = hoy
            fecha_valida = False
    else:
        fecha_consulta = hoy
    return hoy, fecha_consulta, fecha_valida


def _apellidos_disponibles(pedidos):
    apellidos = {
        (pedido.alumno.apellido_paterno or '').strip()
        for pedido in pedidos
        if (pedido.alumno.apellido_paterno or '').strip()
    }
    return sorted(apellidos, key=str.casefold)


def _filtrar_pedidos(pedidos, query='', apellido=''):
    q = (query or '').strip().lower()
    ap = (apellido or '').strip().lower()
    resultado = []
    for pedido in pedidos:
        alumno = pedido.alumno
        if ap:
            apellidos_alumno = {
                (alumno.apellido_paterno or '').strip().lower(),
                (alumno.apellido_materno or '').strip().lower(),
            }
            if ap not in apellidos_alumno:
                continue
        if q:
            campos = [
                pedido.folio,
                alumno.nombre,
                alumno.apellido_paterno,
                alumno.apellido_materno,
                alumno.nombre_completo,
                alumno.matricula,
            ]
            if not any(q in (c or '').lower() for c in campos):
                continue
        resultado.append(pedido)
    return resultado


def _url_pedidos_aceptados(fecha=None, estado='', query='', apellido=''):
    params = {}
    if fecha:
        params['fecha'] = fecha.isoformat() if hasattr(fecha, 'isoformat') else str(fecha)
    if estado in ('sin_entregar', 'entregado'):
        params['estado'] = estado
    if query:
        params['q'] = query
    if apellido:
        params['apellido'] = apellido
    base = reverse('comedor:pedidos_aceptados')
    return f'{base}?{urlencode(params)}' if params else base


def _url_lista_pedidos(fecha):
    return f"{reverse('comedor:lista_pedidos')}?fecha={fecha.isoformat()}"


@comedor_requerido
def lista_pedidos(request):
    hoy, fecha_consulta, _ = _obtener_fecha_consulta(request)
    query = request.GET.get('q', '').strip()

    todos_pedidos = list(
        Compra.objects.with_daily_number().filter(
            fecha_servicio=fecha_consulta,
        ).select_related('alumno').order_by('creada', 'pk')
    )
    pedidos = _filtrar_pedidos(todos_pedidos, query=query)
    pedidos_aceptados_count = sum(1 for pedido in todos_pedidos if pedido.estado_aceptacion == 'aceptado')

    fechas_historial = Compra.objects.order_by().values_list(
        'fecha_servicio', flat=True,
    ).distinct().order_by('-fecha_servicio')

    return render(request, 'comedor/lista_pedidos.html', {
        'pedidos': pedidos,
        'total_pedidos': len(todos_pedidos),
        'pedidos_aceptados_count': pedidos_aceptados_count,
        'query': query,
        'hoy': hoy,
        'fecha_consulta': fecha_consulta,
        'es_hoy': (fecha_consulta == hoy),
        'puede_gestionar': (fecha_consulta <= hoy),
        'fechas_historial': fechas_historial,
    })


@comedor_requerido
def pedidos_aceptados(request):
    hoy, fecha_consulta, _ = _obtener_fecha_consulta(request)
    estado_filtro = request.GET.get('estado', '')
    if estado_filtro not in ('sin_entregar', 'entregado'):
        estado_filtro = ''
    query = request.GET.get('q', '').strip()
    apellido = request.GET.get('apellido', '').strip()

    todos_aceptados = list(
        Compra.objects.with_daily_number().filter(
            fecha_servicio=fecha_consulta,
            estado_aceptacion='aceptado',
        ).select_related('alumno').order_by('entregado', 'creada')
    )
    apellidos_disponibles = _apellidos_disponibles(todos_aceptados)
    aceptados = _filtrar_pedidos(todos_aceptados, query=query, apellido=apellido)
    sin_entregar = [pedido for pedido in aceptados if not pedido.entregado]
    entregados = [pedido for pedido in aceptados if pedido.entregado]

    fechas_historial = Compra.objects.order_by().values_list(
        'fecha_servicio', flat=True,
    ).distinct().order_by('-fecha_servicio')

    return render(request, 'comedor/pedidos_aceptados.html', {
        'aceptados': aceptados,
        'total_aceptados': len(todos_aceptados),
        'sin_entregar': sin_entregar,
        'entregados': entregados,
        'estado_filtro': estado_filtro,
        'query': query,
        'apellido_filtro': apellido,
        'apellidos_disponibles': apellidos_disponibles,
        'hoy': hoy,
        'fecha_consulta': fecha_consulta,
        'es_hoy': (fecha_consulta == hoy),
        'puede_gestionar': (fecha_consulta <= hoy),
        'fechas_historial': fechas_historial,
    })


def _cargar_bytes_foto_alumno(foto_field):
    if not foto_field:
        return None
    try:
        with foto_field.open('rb') as archivo:
            return archivo.read()
    except Exception:
        pass
    try:
        with open(foto_field.path, 'rb') as archivo:
            return archivo.read()
    except Exception:
        pass
    try:
        url = getattr(foto_field, 'url', '') or str(foto_field)
        if url.startswith('data:image/') and ';base64,' in url:
            return base64.b64decode(url.split(';base64,', 1)[1])
        if url.startswith(('http://', 'https://')):
            with urlopen(url, timeout=5) as respuesta:
                return respuesta.read()
    except Exception:
        return None
    return None


def _preparar_avatar_circular(foto_field, diametro_px=240):
    datos = _cargar_bytes_foto_alumno(foto_field)
    if not datos:
        return None
    try:
        with Image.open(BytesIO(datos)) as img:
            img = ImageOps.exif_transpose(img).convert('RGBA')
            recorte = ImageOps.fit(
                img,
                (diametro_px, diametro_px),
                method=Image.Resampling.LANCZOS,
            )
            fondo = Image.new('RGBA', (diametro_px, diametro_px), (255, 255, 255, 255))
            mascara = Image.new('L', (diametro_px, diametro_px), 0)
            ImageDraw.Draw(mascara).ellipse((0, 0, diametro_px - 1, diametro_px - 1), fill=255)
            fondo.paste(recorte, (0, 0), mascara)
            salida = BytesIO()
            fondo.convert('RGB').save(salida, format='PNG')
            salida.seek(0)
            return ImageReader(salida)
    except Exception:
        return None


def _preparar_imagen_firma(firma_field, ancho_px=420, alto_px=90):
    datos = _cargar_bytes_foto_alumno(firma_field)
    if not datos:
        return None
    try:
        with Image.open(BytesIO(datos)) as img:
            img = ImageOps.exif_transpose(img).convert('RGBA')
            fondo = Image.new('RGBA', img.size, (255, 255, 255, 255))
            fondo.paste(img, (0, 0), img)
            adaptada = fondo.convert('RGB').resize(
                (ancho_px, alto_px),
                resample=Image.Resampling.LANCZOS,
            )
            salida = BytesIO()
            adaptada.save(salida, format='PNG')
            salida.seek(0)
            return ImageReader(salida)
    except Exception:
        return None



def _dibujar_avatar_por_defecto(pdf, cx, cy, radio):
    pdf.saveState()
    p = pdf.beginPath()
    p.circle(cx, cy, radio)
    pdf.clipPath(p, stroke=0, fill=0)

    pdf.setFillColor(colors.HexColor('#f1f3f5'))
    pdf.circle(cx, cy, radio, stroke=0, fill=1)

    pdf.setFillColor(colors.HexColor('#6c757d'))
    pdf.circle(cx, cy + radio * 0.25, radio * 0.36, stroke=0, fill=1)
    pdf.circle(cx, cy - radio * 0.85, radio * 0.72, stroke=0, fill=1)
    pdf.restoreState()


def _dibujar_tarjeta_pedido_pdf(pdf, pedido, x, y, ancho, alto):
    pdf.saveState()
    pdf.setStrokeColor(colors.HexColor('#17352b'))
    pdf.setFillColor(colors.white)
    pdf.setLineWidth(1.2)
    pdf.roundRect(x, y, ancho, alto, 8, stroke=1, fill=1)

    pad = 12
    left_w = 94
    div_x = x + pad + left_w

    pdf.setStrokeColor(colors.HexColor('#dce3df'))
    pdf.setLineWidth(0.8)
    pdf.line(div_x, y + pad, div_x, y + alto - pad)

    # Lado izquierdo: foto de perfil circular y nombre completo debajo
    cx = x + pad + (left_w - 6) / 2.0
    radio = 30.0
    cy = y + alto - pad - radio - 6.0

    avatar = _preparar_avatar_circular(getattr(pedido.alumno, 'foto', None))
    if avatar is not None:
        pdf.drawImage(
            avatar,
            cx - radio,
            cy - radio,
            width=radio * 2,
            height=radio * 2,
            preserveAspectRatio=True,
            mask='auto',
        )
    else:
        _dibujar_avatar_por_defecto(pdf, cx, cy, radio)

    pdf.setStrokeColor(colors.HexColor('#adb5bd'))
    pdf.setLineWidth(1.0)
    pdf.circle(cx, cy, radio, stroke=1, fill=0)

    nombre = (pedido.alumno.nombre_completo or str(pedido.alumno)).strip()
    lineas_nombre = simpleSplit(nombre, 'Helvetica-Bold', 9.5, left_w - 8)
    pdf.setFont('Helvetica-Bold', 9.5)
    pdf.setFillColor(colors.HexColor('#16231e'))
    nombre_y = cy - radio - 14.0
    for linea in lineas_nombre[:4]:
        if nombre_y < y + pad + 2:
            break
        pdf.drawCentredString(cx, nombre_y, linea)
        nombre_y -= 11.5

    # Lado derecho: fecha de realización arriba y listado de comidas debajo
    rx = div_x + 10.0
    rw = (x + ancho - pad) - rx
    ry = y + alto - pad - 12.0

    fecha_str = pedido.fecha_servicio.strftime('%d/%m/%Y')
    pdf.setFont('Helvetica-Bold', 9.0)
    pdf.setFillColor(colors.HexColor('#17352b'))
    pdf.drawString(rx, ry, f'Folio: {pedido.folio}')

    ry -= 11.5
    pdf.setFont('Helvetica', 8.5)
    pdf.setFillColor(colors.HexColor('#4d5d56'))
    pdf.drawString(rx, ry, f'Fecha: {fecha_str}')

    ry -= 8.0
    pdf.setStrokeColor(colors.HexColor('#cdd5d1'))
    pdf.setLineWidth(0.6)
    pdf.line(rx, ry, rx + rw, ry)

    ry -= 13.0
    pdf.setFont('Helvetica-Bold', 8.5)
    pdf.setFillColor(colors.HexColor('#4d5d56'))
    pdf.drawString(rx, ry, 'Comidas:')
    ry -= 12.0

    pdf.setFont('Helvetica', 9.0)
    pdf.setFillColor(colors.HexColor('#16231e'))

    firma_reader = (
        _preparar_imagen_firma(getattr(pedido, 'firma_entrega', None))
        if getattr(pedido, 'entregado', False)
        else None
    )
    limite_items_y = y + pad + 50.0 if firma_reader is not None else y + pad + 12.0

    alimentos = pedido.alimentos if isinstance(pedido.alimentos, list) else []
    total_alimentos = len(alimentos)
    items_truncados = False
    for indice, item in enumerate(alimentos):
        if isinstance(item, dict):
            nombre_comida = str(item.get('nombre', '')).strip()
            cantidad = item.get('cantidad')
        else:
            nombre_comida = str(item).strip()
            cantidad = None

        if not nombre_comida:
            continue

        if cantidad not in (None, ''):
            texto_item = f'• {cantidad}x {nombre_comida}'
        else:
            texto_item = f'• {nombre_comida}'

        lineas_item = simpleSplit(texto_item, 'Helvetica', 9.0, rw)
        for i_linea, linea in enumerate(lineas_item):
            restantes = total_alimentos - indice - 1
            if ry < limite_items_y and (restantes > 0 or i_linea < len(lineas_item) - 1):
                pdf.setFont('Helvetica-Oblique', 8.0)
                pdf.drawString(rx, max(limite_items_y - 10.0, ry), f'... (+{restantes + 1} más)')
                items_truncados = True
                break
            pdf.drawString(rx if i_linea == 0 else rx + 8.0, ry, linea)
            ry -= 11.0
        if items_truncados:
            break
        ry -= 1.5

    if firma_reader is not None:
        firma_y = y + pad + 2.0
        firma_w = rw
        firma_h = 30.0
        pdf.setFont('Helvetica-Bold', 7.5)
        pdf.setFillColor(colors.HexColor('#4d5d56'))
        pdf.drawString(rx, firma_y + firma_h + 3.0, 'Firma de recibido:')
        pdf.drawImage(
            firma_reader,
            rx,
            firma_y,
            width=firma_w,
            height=firma_h,
            preserveAspectRatio=False,
        )
        pdf.setStrokeColor(colors.HexColor('#cdd5d1'))
        pdf.setLineWidth(0.5)
        pdf.rect(rx, firma_y, firma_w, firma_h, stroke=1, fill=0)

    pdf.restoreState()


def _construir_pdf_pedidos(pedidos):
    buffer = BytesIO()
    ancho_pagina, alto_pagina = LETTER
    pdf = canvas.Canvas(buffer, pagesize=LETTER)
    pdf.setTitle('Pedidos aceptados para lonches')

    columnas = 2
    filas = 3
    por_pagina = columnas * filas  # 6 tarjetas por página (2x3)

    margen_x = 28.0
    margen_sup = 28.0
    margen_inf = 28.0
    sep_x = 16.0
    sep_y = 16.0

    ancho_tarjeta = (ancho_pagina - (2 * margen_x) - sep_x) / columnas
    alto_tarjeta = (alto_pagina - margen_sup - margen_inf - (sep_y * (filas - 1))) / filas

    lista_pedidos = list(pedidos)
    for indice, pedido in enumerate(lista_pedidos):
        pos_en_pagina = indice % por_pagina
        if indice > 0 and pos_en_pagina == 0:
            pdf.showPage()

        fila = pos_en_pagina // columnas
        columna = pos_en_pagina % columnas

        x = margen_x + columna * (ancho_tarjeta + sep_x)
        y = alto_pagina - margen_sup - (fila + 1) * alto_tarjeta - (fila * sep_y)

        _dibujar_tarjeta_pedido_pdf(pdf, pedido, x, y, ancho_tarjeta, alto_tarjeta)

    pdf.save()
    buffer.seek(0)
    return buffer.getvalue()


@comedor_requerido
def generar_pdf_pedidos(request):
    hoy, fecha_consulta, fecha_valida = _obtener_fecha_consulta(request)
    if not fecha_valida:
        messages.error(request, 'La fecha solicitada no es válida.')
        return redirect('comedor:lista_pedidos')

    if fecha_consulta > hoy:
        messages.error(request, 'No se puede generar el PDF para una tanda futura.')
        return redirect(_url_lista_pedidos(fecha_consulta))

    pedidos_aceptados = list(
        Compra.objects.with_daily_number().filter(
            fecha_servicio=fecha_consulta,
            estado_aceptacion='aceptado',
        ).select_related('alumno').order_by('creada')
    )

    if not pedidos_aceptados:
        messages.warning(request, 'No hay pedidos aceptados para generar el PDF en esta fecha.')
        return redirect(_url_lista_pedidos(fecha_consulta))

    contenido_pdf = _construir_pdf_pedidos(pedidos_aceptados)
    nombre_archivo = f'lonches_{fecha_consulta.isoformat()}.pdf'
    respuesta = HttpResponse(contenido_pdf, content_type='application/pdf')
    respuesta['Content-Disposition'] = f'inline; filename="{nombre_archivo}"'
    respuesta['Cache-Control'] = 'no-store, no-cache, must-revalidate'
    return respuesta

@comedor_requerido
@require_POST
def aceptar_pedido(request, pk):
    pedido = get_object_or_404(Compra, pk=pk)
    horario = HorarioPedidos.objects.filter(pk=1).first() or HorarioPedidos()
    fecha_actual = horario.fecha_servicio_actual()

    if pedido.fecha_servicio > fecha_actual:
        messages.error(request, 'No se pueden gestionar pedidos de una tanda futura.')
        return redirect(_url_lista_pedidos(pedido.fecha_servicio))

    if pedido.estado_aceptacion == 'pendiente':
        pedido.estado_aceptacion = 'aceptado'
        pedido.save()
        messages.success(request, f'Pedido {pedido.folio} aceptado.')

    return redirect(_url_lista_pedidos(pedido.fecha_servicio))

@comedor_requerido
def ver_detalles_pedido(request, pk):
    pedido = get_object_or_404(Compra, pk=pk)
    horario = HorarioPedidos.objects.filter(pk=1).first() or HorarioPedidos()
    return render(request, 'comedor/detalles_pedido.html', {
        'pedido': pedido,
        'comprobante_pdf': pedido.comprobante.name.lower().endswith('.pdf'),
        'fecha_consulta': pedido.fecha_servicio,
        'puede_gestionar': pedido.fecha_servicio <= horario.fecha_servicio_actual(),
    })


@comedor_requerido
def ver_comprobante_pedido(request, pk):
    pedido = get_object_or_404(Compra, pk=pk)
    tipo_contenido, _ = mimetypes.guess_type(pedido.comprobante.name)
    respuesta = FileResponse(
        pedido.comprobante.open('rb'),
        content_type=tipo_contenido or 'application/octet-stream',
    )
    respuesta['X-Content-Type-Options'] = 'nosniff'
    return respuesta


@comedor_requerido
@require_POST
def rechazar_pedido(request, pk):
    pedido = get_object_or_404(Compra, pk=pk)
    horario = HorarioPedidos.objects.filter(pk=1).first() or HorarioPedidos()
    if pedido.fecha_servicio > horario.fecha_servicio_actual():
        messages.error(request, 'No se pueden gestionar pedidos de una tanda futura.')
        return redirect(_url_lista_pedidos(pedido.fecha_servicio))

    razon = request.POST.get('razon_rechazo', '').strip()
    if not razon:
        messages.error(request, 'Debes indicar una razón para cancelar el pedido.')
        return redirect(_url_lista_pedidos(pedido.fecha_servicio))

    if pedido.estado_aceptacion == 'pendiente':
        pedido.estado_aceptacion = 'rechazado'
        if hasattr(pedido, 'razon_rechazo'):
            pedido.razon_rechazo = razon
        pedido.save()
        messages.success(request, f'Pedido {pedido.folio} cancelado.')

    return redirect(_url_lista_pedidos(pedido.fecha_servicio))


@comedor_requerido
@require_POST
def cambiar_estado_entrega(request, pk):
    pedido = get_object_or_404(Compra, pk=pk)
    horario = HorarioPedidos.objects.filter(pk=1).first() or HorarioPedidos()
    fecha_actual = horario.fecha_servicio_actual()

    if pedido.fecha_servicio > fecha_actual:
        messages.error(request, 'No se pueden gestionar pedidos de una tanda futura.')
        return redirect(f"{reverse('comedor:pedidos_aceptados')}?fecha={pedido.fecha_servicio.isoformat()}")

    if pedido.estado_aceptacion != 'aceptado':
        messages.error(request, 'Solo los pedidos aceptados pueden cambiar su estado de entrega.')
        return redirect(_url_pedidos_aceptados(fecha=pedido.fecha_servicio))

    valor = request.POST.get('entregado')
    estado_filtro = request.POST.get('estado', '')
    query = request.POST.get('q', '').strip()
    apellido = request.POST.get('apellido', '').strip()
    url_destino = _url_pedidos_aceptados(
        fecha=pedido.fecha_servicio,
        estado=estado_filtro,
        query=query,
        apellido=apellido,
    )

    if valor in ('1', 'true'):
        # Requiere firma para marcar como entregado
        firma = request.FILES.get('firma')
        if not firma:
            messages.error(request, 'Debes adjuntar la imagen de la firma de quien recibe el pedido.')
            return redirect(url_destino)
        try:
            with Image.open(firma) as img:
                img.verify()
            firma.seek(0)
        except Exception:
            messages.error(request, 'El archivo de la firma debe ser una imagen válida.')
            return redirect(url_destino)
        pedido.entregado = True
        pedido.firma_entrega = firma
        pedido.save(update_fields=['entregado', 'firma_entrega'])
    elif valor in ('0', 'false'):
        pedido.entregado = False
        if pedido.firma_entrega:
            pedido.firma_entrega.delete(save=False)
        pedido.firma_entrega = None
        pedido.save(update_fields=['entregado', 'firma_entrega'])
    else:
        if not pedido.entregado:
            messages.error(request, 'Debes adjuntar la imagen de la firma de quien recibe el pedido.')
            return redirect(url_destino)
        pedido.entregado = False
        if pedido.firma_entrega:
            pedido.firma_entrega.delete(save=False)
        pedido.firma_entrega = None
        pedido.save(update_fields=['entregado', 'firma_entrega'])

    estado_texto = 'Entregado' if pedido.entregado else 'Sin entregar'
    messages.success(request, f'Pedido {pedido.folio} marcado como {estado_texto}.')
    return redirect(url_destino)
