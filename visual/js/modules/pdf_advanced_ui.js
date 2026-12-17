// visual/js/modules/pdf_advanced_ui.js
// Interface modular offline para PDF/A, Seguranca AES-256, Marca d'Agua,
// Limpar Metadados, Achatar PDF, Rotacionar Paginas e Remover Paginas em Branco.

(function () {
    function escapeHtml(text) {
        return String(text || '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    function extractDownloadFilename(response, fallbackName) {
        const disp = response.headers.get('Content-Disposition') || '';
        const utf8Match = disp.match(/filename\*=UTF-8''([^;\s]+)/i);
        if (utf8Match && utf8Match[1]) {
            try {
                return decodeURIComponent(utf8Match[1]);
            } catch (_) {}
        }
        const plainMatch = disp.match(/filename="?([^";]+)"?/i);
        if (plainMatch && plainMatch[1]) return plainMatch[1];
        return fallbackName;
    }

    const TOOL_CONFIGS = {
        'Converter para PDF/A': {
            endpoint: '/api/pdf-para-pdfa',
            title: 'Converter para PDF/A (ISO 19005)',
            subtitle: 'Padrao de arquivamento definitivo de longo prazo com validacao estrutural.',
            actionLabel: 'Converter para PDF/A',
            renderOptions: () => `
                <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
                    <label class="cursor-pointer">
                        <input type="radio" name="pdfa_level" value="2b" class="peer sr-only" checked>
                        <div class="p-4 rounded-xl border-2 border-slate-200 dark:border-slate-700 peer-checked:border-red-500 peer-checked:bg-red-50 dark:peer-checked:bg-red-950/20">
                            <p class="font-bold text-slate-800 dark:text-slate-100">PDF/A-2b (Recomendado)</p>
                            <p class="text-xs text-slate-500 dark:text-slate-400 mt-1">Preserva transparencias e compressao moderna.</p>
                        </div>
                    </label>
                    <label class="cursor-pointer">
                        <input type="radio" name="pdfa_level" value="1b" class="peer sr-only">
                        <div class="p-4 rounded-xl border-2 border-slate-200 dark:border-slate-700 peer-checked:border-red-500 peer-checked:bg-red-50 dark:peer-checked:bg-red-950/20">
                            <p class="font-bold text-slate-800 dark:text-slate-100">PDF/A-1b (Legado)</p>
                            <p class="text-xs text-slate-500 dark:text-slate-400 mt-1">Compatibilidade estrita com sistemas antigos (PDF 1.4).</p>
                        </div>
                    </label>
                </div>
            `,
            buildPayload: (fd) => {
                const level = document.querySelector('input[name="pdfa_level"]:checked')?.value || '2b';
                fd.append('nivel', level);
            }
        },
        'Proteger / Desbloquear': {
            endpoint: '/api/proteger-pdf',
            title: 'Proteger ou Desbloquear PDF (AES-256)',
            subtitle: 'Criptografe documentos com senha forte ou remova protecao autorizada.',
            actionLabel: 'Aplicar Seguranca',
            renderOptions: () => `
                <div class="flex flex-col gap-4">
                    <div class="grid grid-cols-2 gap-3">
                        <label class="cursor-pointer">
                            <input type="radio" name="sec_mode" value="proteger" class="peer sr-only" checked>
                            <div class="p-3 rounded-xl border-2 border-slate-200 dark:border-slate-700 peer-checked:border-red-500 peer-checked:bg-red-50 dark:peer-checked:bg-red-950/20 text-center font-bold text-sm text-slate-800 dark:text-slate-100">
                                Proteger com Senha
                            </div>
                        </label>
                        <label class="cursor-pointer">
                            <input type="radio" name="sec_mode" value="desbloquear" class="peer sr-only">
                            <div class="p-3 rounded-xl border-2 border-slate-200 dark:border-slate-700 peer-checked:border-red-500 peer-checked:bg-red-50 dark:peer-checked:bg-red-950/20 text-center font-bold text-sm text-slate-800 dark:text-slate-100">
                                Desbloquear PDF
                            </div>
                        </label>
                    </div>
                    <div>
                        <label class="block text-xs font-bold uppercase tracking-wider text-slate-600 dark:text-slate-300 mb-1.5">Senha do Documento</label>
                        <input id="sec-password" type="password" placeholder="Digite a senha..." class="w-full px-4 py-2.5 rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100">
                    </div>
                </div>
            `,
            resolveEndpoint: () => {
                const mode = document.querySelector('input[name="sec_mode"]:checked')?.value || 'proteger';
                return mode === 'desbloquear' ? '/api/desbloquear-pdf' : '/api/proteger-pdf';
            },
            buildPayload: (fd) => {
                const mode = document.querySelector('input[name="sec_mode"]:checked')?.value || 'proteger';
                const senha = (document.getElementById('sec-password')?.value || '').trim();
                if (!senha) throw new Error('Informe a senha do documento.');
                if (mode === 'desbloquear') {
                    fd.append('senha', senha);
                } else {
                    fd.append('senha_usuario', senha);
                }
            }
        },
        "Marca d'Água": {
            endpoint: '/api/marca-dagua-pdf',
            title: "Aplicar Marca d'Agua / Carimbo",
            subtitle: 'Insere carimbo textual em todas as paginas do documento.',
            actionLabel: "Aplicar Marca d'Agua",
            renderOptions: () => `
                <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
                    <div class="md:col-span-2">
                        <label class="block text-xs font-bold uppercase tracking-wider text-slate-600 dark:text-slate-300 mb-1.5">Texto do Carimbo</label>
                        <input id="wm-text" type="text" value="CONFIDENCIAL" maxlength="80" class="w-full px-4 py-2.5 rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100">
                    </div>
                    <div>
                        <label class="block text-xs font-bold uppercase tracking-wider text-slate-600 dark:text-slate-300 mb-1.5">Posicao</label>
                        <select id="wm-position" class="w-full px-4 py-2.5 rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100">
                            <option value="diagonal">Diagonal Central</option>
                            <option value="center">Central Horizontal</option>
                            <option value="top_center">Cabecalho (Topo)</option>
                            <option value="bottom_center">Rodape (Base)</option>
                        </select>
                    </div>
                    <div>
                        <label class="block text-xs font-bold uppercase tracking-wider text-slate-600 dark:text-slate-300 mb-1.5">Opacidade (0.1 a 0.9)</label>
                        <input id="wm-opacity" type="number" min="0.1" max="0.9" step="0.05" value="0.25" class="w-full px-4 py-2.5 rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100">
                    </div>
                </div>
            `,
            buildPayload: (fd) => {
                const texto = (document.getElementById('wm-text')?.value || '').trim();
                if (!texto) throw new Error('Informe o texto do carimbo.');
                fd.append('texto', texto);
                fd.append('posicao', document.getElementById('wm-position')?.value || 'diagonal');
                fd.append('opacidade', document.getElementById('wm-opacity')?.value || '0.25');
            }
        },
        'Limpar Metadados': {
            endpoint: '/api/limpar-metadados-pdf',
            title: 'Limpar Metadados (Privacidade)',
            subtitle: 'Remove autor, titulo interno, historico XMP e datas de criacao do arquivo.',
            actionLabel: 'Higienizar PDF(s)',
            renderOptions: () => `
                <div class="flex flex-col gap-3">
                    <div class="p-4 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 text-sm text-slate-600 dark:text-slate-300">
                        Todos os campos Info, XML/XMP embutidos e marcadores de software serao removidos antes da gravacao final.
                    </div>
                    <label class="flex items-center gap-2.5 text-sm text-slate-700 dark:text-slate-200 cursor-pointer">
                        <input id="meta-remove-annots" type="checkbox" class="w-4 h-4 rounded border-slate-300 text-red-600">
                        <span>Remover tambem anotacoes, comentarios e links clicaveis</span>
                    </label>
                </div>
            `,
            buildPayload: (fd) => {
                const rm = document.getElementById('meta-remove-annots')?.checked ? 'true' : 'false';
                fd.append('remover_anotacoes', rm);
            }
        },
        'Achatar PDF': {
            endpoint: '/api/achatar-pdf',
            title: 'Achatar PDF (Flatten)',
            subtitle: 'Consolida campos preenchiveis e anotacoes no conteudo da pagina.',
            actionLabel: 'Achatar Documento(s)',
            renderOptions: () => `
                <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
                    <label class="cursor-pointer">
                        <input type="radio" name="flatten_mode" value="formularios" class="peer sr-only" checked>
                        <div class="p-4 rounded-xl border-2 border-slate-200 dark:border-slate-700 peer-checked:border-red-500 peer-checked:bg-red-50 dark:peer-checked:bg-red-950/20">
                            <p class="font-bold text-slate-800 dark:text-slate-100">Preservar Texto</p>
                            <p class="text-xs text-slate-500 dark:text-slate-400 mt-1">Fixa apenas campos de formulario e anotacoes.</p>
                        </div>
                    </label>
                    <label class="cursor-pointer">
                        <input type="radio" name="flatten_mode" value="rasterizar" class="peer sr-only">
                        <div class="p-4 rounded-xl border-2 border-slate-200 dark:border-slate-700 peer-checked:border-red-500 peer-checked:bg-red-50 dark:peer-checked:bg-red-950/20">
                            <p class="font-bold text-slate-800 dark:text-slate-100">Rasterizar Paginas</p>
                            <p class="text-xs text-slate-500 dark:text-slate-400 mt-1">Converte cada pagina em imagem imutavel.</p>
                        </div>
                    </label>
                </div>
            `,
            buildPayload: (fd) => {
                const modo = document.querySelector('input[name="flatten_mode"]:checked')?.value || 'formularios';
                fd.append('modo', modo);
            }
        },
        'Rotacionar Páginas': {
            endpoint: '/api/rotacionar-pdf',
            title: 'Rotacionar Paginas',
            subtitle: 'Corrija a orientacao de todas as paginas ou apenas de intervalos especificos.',
            actionLabel: 'Rotacionar PDF(s)',
            renderOptions: () => `
                <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
                    <div>
                        <label class="block text-xs font-bold uppercase tracking-wider text-slate-600 dark:text-slate-300 mb-1.5">Angulo (Horario)</label>
                        <select id="rot-angle" class="w-full px-4 py-2.5 rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100">
                            <option value="90">90 graus</option>
                            <option value="180">180 graus</option>
                            <option value="270">270 graus (90 anti-horario)</option>
                        </select>
                    </div>
                    <div>
                        <label class="block text-xs font-bold uppercase tracking-wider text-slate-600 dark:text-slate-300 mb-1.5">Paginas (Opcional)</label>
                        <input id="rot-pages" type="text" placeholder="Todas ou ex.: 1-3, 5" class="w-full px-4 py-2.5 rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100">
                    </div>
                </div>
            `,
            buildPayload: (fd) => {
                fd.append('angulo', document.getElementById('rot-angle')?.value || '90');
                const ranges = (document.getElementById('rot-pages')?.value || '').trim();
                if (ranges) fd.append('ranges', ranges);
            }
        },
        'Remover Pág. em Branco': {
            endpoint: '/api/remover-paginas-brancas',
            title: 'Remover Paginas em Branco',
            subtitle: 'Detecta e descarta automaticamente versos vazios ou folhas sem conteudo.',
            actionLabel: 'Limpar Paginas Vazias',
            renderOptions: () => `
                <div class="p-4 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 text-sm text-slate-600 dark:text-slate-300">
                    Paginas sem texto relevante e com preenchimento minimo serao descartadas preservando o restante do PDF.
                </div>
            `,
            buildPayload: () => {}
        }
    };

    window.setupAdvancedPdfToolEditor = function (toolTitle, files) {
        const cfg = TOOL_CONFIGS[toolTitle];
        if (!cfg) return;

        const uploadContainer = document.getElementById('upload-container');
        if (!uploadContainer) return;

        const list = Array.from(files || []);
        const totalBytes = list.reduce((acc, f) => acc + (f.size || 0), 0);

        uploadContainer.innerHTML = '';
        uploadContainer.className = 'w-full max-w-4xl mx-auto py-8 animate-fade-in';

        const panel = document.createElement('div');
        panel.className = 'bg-white dark:bg-slate-900 rounded-2xl shadow-sm border border-slate-200 dark:border-slate-800 p-6 md:p-8 flex flex-col gap-6';
        panel.innerHTML = `
            <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-4 border-b border-slate-100 dark:border-slate-800 pb-4">
                <div>
                    <h2 class="text-2xl font-bold text-slate-900 dark:text-slate-100">${escapeHtml(cfg.title)}</h2>
                    <p class="text-sm text-slate-500 dark:text-slate-400 mt-1">${escapeHtml(cfg.subtitle)}</p>
                </div>
                <button id="adv-back-btn" class="px-4 py-2 rounded-xl border border-slate-200 dark:border-slate-700 text-sm font-semibold text-slate-600 dark:text-slate-300 hover:text-red-600">
                    Cancelar e Voltar
                </button>
            </div>

            <div class="bg-slate-50 dark:bg-slate-800/50 rounded-xl p-4 border border-slate-200 dark:border-slate-700/80">
                <p class="text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400 mb-2">Arquivos Selecionados (${list.length})</p>
                <ul class="space-y-1 text-sm text-slate-700 dark:text-slate-200 max-h-40 overflow-y-auto">
                    ${list.map((f) => `<li class="truncate">• ${escapeHtml(f.name)}</li>`).join('')}
                </ul>
            </div>

            <div>${cfg.renderOptions()}</div>

            <div class="flex justify-end pt-2">
                <button id="adv-submit-btn" class="bg-red-600 hover:bg-red-700 text-white font-bold px-8 py-3.5 rounded-xl shadow-md transition-all cursor-pointer">
                    ${escapeHtml(cfg.actionLabel)}
                </button>
            </div>
        `;

        uploadContainer.appendChild(panel);

        document.getElementById('adv-back-btn').onclick = () => {
            if (typeof window.closeUploadArea === 'function') window.closeUploadArea(true);
        };

        document.getElementById('adv-submit-btn').onclick = async () => {
            const btn = document.getElementById('adv-submit-btn');
            const fd = new FormData();
            list.forEach((f) => fd.append('files', f));
            try {
                cfg.buildPayload(fd);
            } catch (valErr) {
                if (window.showToast) window.showToast(valErr.message, 'warning');
                return;
            }

            const endpoint = cfg.resolveEndpoint ? cfg.resolveEndpoint() : cfg.endpoint;
            const defaultOut = list.length > 1 ? 'resultado.zip' : (list[0]?.name || 'resultado.pdf');
            const saveFile = typeof window.getFileSaver === 'function' ? await window.getFileSaver(defaultOut) : null;
            if (saveFile === null && window.showSaveFilePicker) return;

            const resp = await window.fetchWithProgress(endpoint, {
                method: 'POST',
                body: fd,
                title: cfg.title,
                filename: list[0]?.name || 'documento.pdf',
                fileSize: totalBytes,
                button: btn,
            });

            if (!resp.ok) {
                let errMsg = 'Falha ao processar arquivo.';
                try {
                    const data = await resp.json();
                    errMsg = data.detail || data.error || errMsg;
                } catch (_) {}
                if (window.showToast) window.showToast(errMsg, 'error');
                return;
            }

            const blob = await resp.blob();
            const finalName = extractDownloadFilename(resp, defaultOut);
            if (typeof saveFile === 'function') {
                await saveFile(blob, finalName);
            }
            if (window.showToast) window.showToast('Processamento concluido com sucesso!', 'success');
        };
    };
})();
