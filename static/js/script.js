(() => {
  "use strict";

  const state = {
    templateId: null,
    templateFilename: null,
    hasPlaceholder: false,
    requiresManualSelection: false,
    sourceFormat: "pdf",
    pageCount: 1,
    pagesMeta: [],
    selectedPageIndex: 0,
    pdfDocProxy: null,
    pageWidth: 842,
    pageHeight: 595,
    selectionBoxPdf: null, // { x0, y0, x1, y1, page_index: 0 }
    ocrSuggestedBox: null,
    listFile: null,
    importedNames: [],
    importedFilename: null,
    reviewUploadId: null,
    reviewMeta: null,
    fontFile: null,
    fonts: [],
    fontCategories: [],
    activeFontCategory: "All",
    selectedFontId: null,
    selectedFontName: "Auto (Template / Unicode Fallback)",
    loadedFontFamilies: new Set(),
    bold: false,
    italic: false,
    validatedNames: [],
    duplicatesRemoved: 0,
    isGenerating: false,
    activeJobId: null,
    cancelRequested: false,
    genStartTime: 0,
    elapsedTimer: null,
    lastFailedNames: [],
    reviewPage: 1,
    reviewPerPage: 50,
    reviewSearch: "",
    reviewEmptyRows: 0,
    indivPage: 1,
    indivJobId: null,
    indivTotal: 0,
    pollTimer: null,
    previewDebounce: null,
  };

  // DOM Elements
  const el = {
    toastContainer: document.getElementById("toastContainer"),

    // Template
    templateDropzone: document.getElementById("templateDropzone"),
    templateFileInput: document.getElementById("templateFileInput"),
    templateUploading: document.getElementById("templateUploading"),
    templateInfo: document.getElementById("templateInfo"),
    templateFilename: document.getElementById("templateFilename"),
    templateMetaDetails: document.getElementById("templateMetaDetails"),
    templateFormatBadge: document.getElementById("templateFormatBadge"),
    replaceTemplateBtn: document.getElementById("replaceTemplateBtn"),
    removeTemplateBtn: document.getElementById("removeTemplateBtn"),
    templatePreviewBox: document.getElementById("templatePreviewBox"),
    classificationBadge: document.getElementById("classificationBadge"),
    pageSelectorWrap: document.getElementById("pageSelectorWrap"),
    templatePageSelect: document.getElementById("templatePageSelect"),
    templateDiagBadge: document.getElementById("templateDiagBadge"),
    resetSelectionBtn: document.getElementById("resetSelectionBtn"),
    manualSelectHint: document.getElementById("manualSelectHint"),
    previewStage: document.getElementById("previewStage"),
    pdfPreviewCanvas: document.getElementById("pdfPreviewCanvas"),
    templatePreviewImg: document.getElementById("templatePreviewImg"),
    selectionBox: document.getElementById("selectionBox"),
    selectionSampleLabel: document.getElementById("selectionSampleLabel"),
    selectionResizeHandle: document.getElementById("selectionResizeHandle"),
    selectionCoordsBar: document.getElementById("selectionCoordsBar"),
    selectionCoordsText: document.getElementById("selectionCoordsText"),
    renderLivePreviewBtn: document.getElementById("renderLivePreviewBtn"),
    liveSampleBox: document.getElementById("liveSampleBox"),
    liveSampleImg: document.getElementById("liveSampleImg"),
    closeLivePreviewBtn: document.getElementById("closeLivePreviewBtn"),
    ocrDiagnosticBox: document.getElementById("ocrDiagnosticBox"),
    ocrConfidencePill: document.getElementById("ocrConfidencePill"),
    ocrMessage: document.getElementById("ocrMessage"),
    ocrSuggestedWrap: document.getElementById("ocrSuggestedWrap"),
    useOcrBoxBtn: document.getElementById("useOcrBoxBtn"),
    ocrExtractedText: document.getElementById("ocrExtractedText"),
    pdfDiagnosticBox: document.getElementById("pdfDiagnosticBox"),
    diagnosticStatusPill: document.getElementById("diagnosticStatusPill"),
    diagnosticMessage: document.getElementById("diagnosticMessage"),
    diagnosticExtractedText: document.getElementById("diagnosticExtractedText"),

    // Recipients
    namesTextarea: document.getElementById("namesTextarea"),
    manualCount: document.getElementById("manualCount"),
    clearTextBtn: document.getElementById("clearTextBtn"),
    listDropzone: document.getElementById("listDropzone"),
    listFileInput: document.getElementById("listFileInput"),
    importedCount: document.getElementById("importedCount"),
    clearFileBtn: document.getElementById("clearFileBtn"),
    importedFileInfo: document.getElementById("importedFileInfo"),
    importedFilename: document.getElementById("importedFilename"),
    importedBadge: document.getElementById("importedBadge"),
    importedPreviewList: document.getElementById("importedPreviewList"),
    validateListBtn: document.getElementById("validateListBtn"),
    previewStatsText: document.getElementById("previewStatsText"),
    combinedPreviewBox: document.getElementById("combinedPreviewBox"),
    combinedCount: document.getElementById("combinedCount"),
    duplicatesBadge: document.getElementById("duplicatesBadge"),
    combinedChips: document.getElementById("combinedChips"),

    // Recipient Review Panel
    recipientReviewPanel: document.getElementById("recipientReviewPanel"),
    reviewSubtext: document.getElementById("reviewSubtext"),
    reviewTotalBadge: document.getElementById("reviewTotalBadge"),
    reviewCountBadge: document.getElementById("reviewCountBadge"),
    reviewDupBadge: document.getElementById("reviewDupBadge"),
    reviewEmptyBadge: document.getElementById("reviewEmptyBadge"),
    reviewSelectors: document.getElementById("reviewSelectors"),
    reviewSheetWrap: document.getElementById("reviewSheetWrap"),
    reviewSheetSelect: document.getElementById("reviewSheetSelect"),
    reviewColumnWrap: document.getElementById("reviewColumnWrap"),
    reviewColumnSelect: document.getElementById("reviewColumnSelect"),
    reviewSourceWrap: document.getElementById("reviewSourceWrap"),
    reviewSourceSelect: document.getElementById("reviewSourceSelect"),
    reviewFieldWrap: document.getElementById("reviewFieldWrap"),
    reviewFieldSelect: document.getElementById("reviewFieldSelect"),
    reviewAddInput: document.getElementById("reviewAddInput"),
    reviewAddBtn: document.getElementById("reviewAddBtn"),
    reviewSearchInput: document.getElementById("reviewSearchInput"),
    reviewDedupBtn: document.getElementById("reviewDedupBtn"),
    reviewClearBtn: document.getElementById("reviewClearBtn"),
    reviewEditableList: document.getElementById("reviewEditableList"),
    reviewPagination: document.getElementById("reviewPagination"),
    reviewPrevPageBtn: document.getElementById("reviewPrevPageBtn"),
    reviewNextPageBtn: document.getElementById("reviewNextPageBtn"),
    reviewPageInfo: document.getElementById("reviewPageInfo"),
    reviewCancelBtn: document.getElementById("reviewCancelBtn"),
    reviewConfirmBtn: document.getElementById("reviewConfirmBtn"),
    importUploadProgress: document.getElementById("importUploadProgress"),
    importUploadText: document.getElementById("importUploadText"),
    importUploadPercent: document.getElementById("importUploadPercent"),
    importUploadBar: document.getElementById("importUploadBar"),

    // Font Gallery & Customization
    gallerySampleInput: document.getElementById("gallerySampleInput"),
    selectedFontName: document.getElementById("selectedFontName"),
    clearSelectedFontBtn: document.getElementById("clearSelectedFontBtn"),
    fontCategoryPills: document.getElementById("fontCategoryPills"),
    fontGalleryGrid: document.getElementById("fontGalleryGrid"),
    fontDropzone: document.getElementById("fontDropzone"),
    fontFileInput: document.getElementById("fontFileInput"),
    fontInfo: document.getElementById("fontInfo"),
    fontFilename: document.getElementById("fontFilename"),
    fontMetaDetails: document.getElementById("fontMetaDetails"),
    removeFontBtn: document.getElementById("removeFontBtn"),

    // Settings & Summary
    filenamePrefix: document.getElementById("filenamePrefix"),
    fontSizeOverride: document.getElementById("fontSizeOverride"),
    textColorInput: document.getElementById("textColorInput"),
    textColorHex: document.getElementById("textColorHex"),
    alignmentSelect: document.getElementById("alignmentSelect"),
    boldToggleBtn: document.getElementById("boldToggleBtn"),
    italicToggleBtn: document.getElementById("italicToggleBtn"),
    letterSpacingInput: document.getElementById("letterSpacingInput"),
    sampleNameInput: document.getElementById("sampleNameInput"),
    preserveStyleCheck: document.getElementById("preserveStyleCheck"),
    autoFitCheck: document.getElementById("autoFitCheck"),
    sumTemplate: document.getElementById("sumTemplate"),
    sumTotalNames: document.getElementById("sumTotalNames"),
    sumDuplicates: document.getElementById("sumDuplicates"),
    sumGenerated: document.getElementById("sumGenerated"),
    sumFailed: document.getElementById("sumFailed"),

    // Actions & Progress
    generateBtn: document.getElementById("generateBtn"),
    progressSection: document.getElementById("progressSection"),
    progressStatusText: document.getElementById("progressStatusText"),
    progressPercent: document.getElementById("progressPercent"),
    progressBar: document.getElementById("progressBar"),
    progressDetail: document.getElementById("progressDetail"),
    progressElapsed: document.getElementById("progressElapsed"),
    progressStages: document.getElementById("progressStages"),
    cancelGenBtn: document.getElementById("cancelGenBtn"),
    resultsSection: document.getElementById("resultsSection"),
    resultBanner: document.getElementById("resultBanner"),
    resultSummaryText: document.getElementById("resultSummaryText"),
    failuresBox: document.getElementById("failuresBox"),
    failuresList: document.getElementById("failuresList"),
    retryFailedBtn: document.getElementById("retryFailedBtn"),
    downloadSection: document.getElementById("downloadSection"),
    downloadZipBtn: document.getElementById("downloadZipBtn"),
    downloadMetaNote: document.getElementById("downloadMetaNote"),
    individualPdfsBox: document.getElementById("individualPdfsBox"),
    individualPdfsCount: document.getElementById("individualPdfsCount"),
    individualPdfsList: document.getElementById("individualPdfsList"),
    individualPdfsPagination: document.getElementById("individualPdfsPagination"),
    indivPrevPageBtn: document.getElementById("indivPrevPageBtn"),
    indivNextPageBtn: document.getElementById("indivNextPageBtn"),
    indivPageInfo: document.getElementById("indivPageInfo"),
  };

  function showToast(message, type = "success") {
    const toast = document.createElement("div");
    toast.className = `toast toast-${type}`;
    toast.textContent = message;
    el.toastContainer.appendChild(toast);
    setTimeout(() => {
      toast.remove();
    }, 4500);
  }

  function formatBytes(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }

  function bindDropzone(zone, input, onFile) {
    zone.addEventListener("click", () => input.click());
    zone.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        input.click();
      }
    });
    zone.addEventListener("dragover", (e) => {
      e.preventDefault();
      zone.classList.add("drag-over");
    });
    zone.addEventListener("dragleave", () => {
      zone.classList.remove("drag-over");
    });
    zone.addEventListener("drop", (e) => {
      e.preventDefault();
      zone.classList.remove("drag-over");
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length > 0) {
        onFile(e.dataTransfer.files[0]);
      }
    });
    input.addEventListener("change", () => {
      if (input.files && input.files.length > 0) {
        onFile(input.files[0]);
        input.value = "";
      }
    });
  }

  function renderPdfDiagnostics(diag, isError) {
    if (!diag) {
      el.pdfDiagnosticBox.classList.add("hidden");
      return;
    }
    el.pdfDiagnosticBox.classList.remove("hidden");
    el.pdfDiagnosticBox.classList.toggle("is-error", Boolean(isError));
    el.diagnosticStatusPill.textContent = diag.status || "checked";
    el.diagnosticMessage.textContent = diag.message || "";
    el.diagnosticExtractedText.textContent = diag.extracted_text || "(No selectable text extracted)";
  }

  function renderOcrDiagnostics(ocr) {
    if (!ocr) {
      el.ocrDiagnosticBox.classList.add("hidden");
      state.ocrSuggestedBox = null;
      return;
    }
    el.ocrDiagnosticBox.classList.remove("hidden");
    el.ocrConfidencePill.textContent = ocr.available ? `${ocr.average_confidence}% confidence` : "Unavailable";
    el.ocrMessage.textContent = ocr.message || "";
    el.ocrExtractedText.textContent = ocr.text || "(No OCR text recognized)";
    state.ocrSuggestedBox = ocr.suggested_box || null;
    el.ocrSuggestedWrap.classList.toggle("hidden", !state.ocrSuggestedBox);
  }

  function getPreviewSurfaceSize() {
    if (!el.pdfPreviewCanvas.classList.contains("hidden") && el.pdfPreviewCanvas.clientWidth > 0) {
      return { w: el.pdfPreviewCanvas.clientWidth, h: el.pdfPreviewCanvas.clientHeight };
    }
    return { w: el.templatePreviewImg.clientWidth, h: el.templatePreviewImg.clientHeight };
  }

  function updateSelectionOverlayFromPdf() {
    const box = state.selectionBoxPdf;
    const { w: imgW, h: imgH } = getPreviewSurfaceSize();
    if (!box || !imgW || !imgH) {
      el.selectionBox.classList.add("hidden");
      el.resetSelectionBtn.classList.add("hidden");
      if (state.requiresManualSelection) {
        el.selectionCoordsText.textContent = "Draw a rectangle on the certificate preview above";
      }
      return;
    }

    const scaleX = imgW / state.pageWidth;
    const scaleY = imgH / state.pageHeight;

    el.selectionBox.style.left = `${box.x0 * scaleX}px`;
    el.selectionBox.style.top = `${box.y0 * scaleY}px`;
    el.selectionBox.style.width = `${(box.x1 - box.x0) * scaleX}px`;
    el.selectionBox.style.height = `${(box.y1 - box.y0) * scaleY}px`;
    el.selectionBox.classList.remove("hidden");
    el.resetSelectionBtn.classList.remove("hidden");

    // Style sample preview label inside the selection box
    const sampleName = (el.sampleNameInput.value || "Akshath CH").trim() || "Akshath CH";
    el.selectionSampleLabel.textContent = sampleName;
    el.selectionSampleLabel.style.color = el.textColorInput.value || "#1A1A1A";
    el.selectionSampleLabel.style.textAlign = el.alignmentSelect.value || "center";

    const ptSize = parseFloat(el.fontSizeOverride.value) || Math.max(12, Math.min(48, (box.y1 - box.y0) * 0.62));
    const lsVal = parseFloat(el.letterSpacingInput ? el.letterSpacingInput.value : "0") || 0;
    el.selectionSampleLabel.style.fontSize = `${Math.max(10, ptSize * scaleY * 0.85)}px`;
    el.selectionSampleLabel.style.fontFamily = state.selectedFontId ? `"certfont_${state.selectedFontId}", sans-serif` : "inherit";
    el.selectionSampleLabel.style.fontWeight = state.bold ? "700" : "400";
    el.selectionSampleLabel.style.fontStyle = state.italic ? "italic" : "normal";
    el.selectionSampleLabel.style.letterSpacing = `${lsVal * scaleX}px`;

    el.selectionCoordsText.textContent =
      `Selected PDF Box: (${Math.round(box.x0)}, ${Math.round(box.y0)}) → (${Math.round(box.x1)}, ${Math.round(box.y1)}) pt`;
  }

  function setSelectionFromPixels(pxLeft, pxTop, pxWidth, pxHeight) {
    const { w: imgW, h: imgH } = getPreviewSurfaceSize();
    if (!imgW || !imgH) return;

    const clampedLeft = Math.max(0, Math.min(pxLeft, imgW - 12));
    const clampedTop = Math.max(0, Math.min(pxTop, imgH - 12));
    const clampedW = Math.max(16, Math.min(pxWidth, imgW - clampedLeft));
    const clampedH = Math.max(14, Math.min(pxHeight, imgH - clampedTop));

    const scaleX = state.pageWidth / imgW;
    const scaleY = state.pageHeight / imgH;

    state.selectionBoxPdf = {
      x0: Number((clampedLeft * scaleX).toFixed(2)),
      y0: Number((clampedTop * scaleY).toFixed(2)),
      x1: Number(((clampedLeft + clampedW) * scaleX).toFixed(2)),
      y1: Number(((clampedTop + clampedH) * scaleY).toFixed(2)),
      page_index: state.selectedPageIndex || 0,
    };
    updateSelectionOverlayFromPdf();
  }

  function initInteractiveSelection() {
    let mode = null; // "draw" | "move" | "resize"
    let startX = 0;
    let startY = 0;
    let initBox = { left: 0, top: 0, width: 0, height: 0 };

    const getLocalCoords = (e) => {
      const rect = el.previewStage.getBoundingClientRect();
      return {
        x: Math.max(0, Math.min(e.clientX - rect.left, rect.width)),
        y: Math.max(0, Math.min(e.clientY - rect.top, rect.height)),
      };
    };

    el.previewStage.addEventListener("pointerdown", (e) => {
      if (!state.templateId) return;
      e.preventDefault();
      el.previewStage.setPointerCapture(e.pointerId);
      const pt = getLocalCoords(e);
      startX = pt.x;
      startY = pt.y;

      if (e.target === el.selectionResizeHandle) {
        mode = "resize";
        initBox = {
          left: parseFloat(el.selectionBox.style.left) || 0,
          top: parseFloat(el.selectionBox.style.top) || 0,
          width: parseFloat(el.selectionBox.style.width) || 60,
          height: parseFloat(el.selectionBox.style.height) || 30,
        };
      } else if (e.target === el.selectionBox) {
        mode = "move";
        initBox = {
          left: parseFloat(el.selectionBox.style.left) || 0,
          top: parseFloat(el.selectionBox.style.top) || 0,
          width: parseFloat(el.selectionBox.style.width) || 60,
          height: parseFloat(el.selectionBox.style.height) || 30,
        };
      } else {
        mode = "draw";
        setSelectionFromPixels(startX, startY, 20, 20);
      }
    });

    el.previewStage.addEventListener("pointermove", (e) => {
      if (!mode) return;
      const pt = getLocalCoords(e);
      const dx = pt.x - startX;
      const dy = pt.y - startY;

      if (mode === "draw") {
        const left = Math.min(startX, pt.x);
        const top = Math.min(startY, pt.y);
        const w = Math.abs(dx);
        const h = Math.abs(dy);
        setSelectionFromPixels(left, top, w, h);
      } else if (mode === "move") {
        setSelectionFromPixels(initBox.left + dx, initBox.top + dy, initBox.width, initBox.height);
      } else if (mode === "resize") {
        setSelectionFromPixels(initBox.left, initBox.top, initBox.width + dx, initBox.height + dy);
      }
    });

    const endDrag = () => {
      mode = null;
    };
    el.previewStage.addEventListener("pointerup", endDrag);
    el.previewStage.addEventListener("pointercancel", endDrag);

    window.addEventListener("resize", () => updateSelectionOverlayFromPdf());
  }

  async function renderBackendLivePreview() {
    if (!state.templateId) {
      showToast("Upload a certificate template first.", "error");
      return;
    }
    if (!state.hasPlaceholder && !state.selectionBoxPdf) {
      showToast("Draw a selection box over the blank recipient-name area first.", "error");
      return;
    }

    el.renderLivePreviewBtn.disabled = true;
    el.renderLivePreviewBtn.textContent = "Rendering...";

    const formData = new FormData();
    formData.append("template_id", state.templateId);
    formData.append("sample_name", (el.sampleNameInput.value || "Priya Sharma").trim() || "Priya Sharma");
    formData.append("text_color", el.textColorInput.value || "#1A1A1A");
    formData.append("alignment", el.alignmentSelect.value || "center");
    formData.append("preserve_style", el.preserveStyleCheck.checked ? "true" : "false");
    formData.append("auto_fit", el.autoFitCheck.checked ? "true" : "false");

    const sizeOverride = el.fontSizeOverride.value.trim();
    if (sizeOverride) formData.append("font_size_override", sizeOverride);
    if (state.selectionBoxPdf) formData.append("selection_box", JSON.stringify(state.selectionBoxPdf));
    if (state.selectedFontId) formData.append("font_id", state.selectedFontId);
    formData.append("bold", state.bold ? "true" : "false");
    formData.append("italic", state.italic ? "true" : "false");
    formData.append("letter_spacing", el.letterSpacingInput ? (el.letterSpacingInput.value || "0") : "0");
    if (state.fontFile) formData.append("font", state.fontFile);

    try {
      const res = await fetch("/render-sample-preview", { method: "POST", body: formData });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.error || "Failed to render live preview.");
      }
      const blob = await res.blob();
      const objUrl = URL.createObjectURL(blob);
      el.liveSampleImg.src = objUrl;
      el.liveSampleBox.classList.remove("hidden");
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      el.renderLivePreviewBtn.disabled = false;
      el.renderLivePreviewBtn.textContent = "Render Live Sample Preview";
    }
  }

  async function renderTemplatePagePreview(pageIdx = 0) {
    if (!state.templateId) return;
    state.selectedPageIndex = pageIdx;

    if (state.pagesMeta && state.pagesMeta[pageIdx]) {
      state.pageWidth = state.pagesMeta[pageIdx].width;
      state.pageHeight = state.pagesMeta[pageIdx].height;
    }

    const isImageSource = ["png", "jpg", "jpeg", "webp"].includes(state.sourceFormat);
    const usePdfJs = !isImageSource && window.pdfjsLib && state.pdfDocProxy;

    if (usePdfJs) {
      try {
        el.templatePreviewImg.classList.add("hidden");
        el.pdfPreviewCanvas.classList.remove("hidden");
        const page = await state.pdfDocProxy.getPage(pageIdx + 1);
        const stageW = Math.max(320, el.previewStage.clientWidth || 640);
        const unscaled = page.getViewport({ scale: 1 });
        const scale = Math.min(2.2, (stageW * (window.devicePixelRatio || 1)) / unscaled.width);
        const viewport = page.getViewport({ scale });
        el.pdfPreviewCanvas.width = Math.floor(viewport.width);
        el.pdfPreviewCanvas.height = Math.floor(viewport.height);
        const ctx = el.pdfPreviewCanvas.getContext("2d");
        await page.render({ canvasContext: ctx, viewport }).promise;
        updateSelectionOverlayFromPdf();
        return;
      } catch (_) {
        // Fallback to backend PNG rendering
      }
    }

    el.pdfPreviewCanvas.classList.add("hidden");
    el.templatePreviewImg.classList.remove("hidden");
    el.templatePreviewImg.onload = () => updateSelectionOverlayFromPdf();
    el.templatePreviewImg.src = `/template-preview/${state.templateId}?page=${pageIdx}&t=${Date.now()}`;
  }

  // --- Module A: Universal Template Upload ---
  const TEMPLATE_EXTS = [".pdf", ".png", ".jpg", ".jpeg", ".webp", ".docx", ".pptx"];

  async function handleTemplateFile(file) {
    const lower = file.name.toLowerCase();
    if (!TEMPLATE_EXTS.some((ext) => lower.endsWith(ext))) {
      showToast("Unsupported template format. Allowed: PDF, PNG, JPG, JPEG, WEBP, DOCX, PPTX.", "error");
      return;
    }

    el.templateUploading.classList.remove("hidden");
    el.pdfDiagnosticBox.classList.add("hidden");
    el.ocrDiagnosticBox.classList.add("hidden");
    el.liveSampleBox.classList.add("hidden");
    const formData = new FormData();
    formData.append("template", file);
    if (state.templateId) {
      formData.append("previous_template_id", state.templateId);
    }

    try {
      const res = await fetch("/upload", { method: "POST", body: formData });
      const data = await res.json();
      if (!res.ok) {
        if (data.diagnostics) {
          renderPdfDiagnostics(data.diagnostics, true);
        }
        throw new Error(data.error || "Failed to upload template.");
      }

      state.templateId = data.template_id;
      state.templateFilename = data.filename;
      state.sourceFormat = data.source_format || "pdf";
      state.pageCount = data.page_count || 1;
      state.pagesMeta = data.pages || [];
      state.selectedPageIndex = 0;
      state.pdfDocProxy = null;
      state.hasPlaceholder = Boolean(data.has_placeholder);
      state.requiresManualSelection = Boolean(data.requires_manual_selection);
      state.pageWidth = data.page_width || 842;
      state.pageHeight = data.page_height || 595;
      state.selectionBoxPdf = null;

      el.templateFilename.textContent = data.filename;
      el.templateFormatBadge.textContent = (data.source_format || "PDF").toUpperCase();
      const modeLabel = data.classification ? data.classification.label : "Template";
      const phText = data.has_placeholder
        ? `${data.placeholder_count} {{NAME}} placeholder(s)`
        : "Manual Selection Mode";
      el.templateMetaDetails.textContent = `${data.size_formatted} · ${data.page_count} page(s) · ${modeLabel} · ${phText}`;
      el.templateInfo.classList.remove("hidden");
      el.templateDropzone.classList.add("hidden");
      el.sumTemplate.textContent = data.filename;

      el.classificationBadge.textContent = modeLabel;
      el.manualSelectHint.classList.toggle("hidden", !state.requiresManualSelection);
      el.selectionCoordsBar.classList.remove("hidden");
      el.selectionBox.classList.add("hidden");
      el.resetSelectionBtn.classList.add("hidden");

      // Multi-page selector
      if (state.pageCount > 1) {
        el.templatePageSelect.innerHTML = "";
        for (let i = 0; i < state.pageCount; i++) {
          const opt = document.createElement("option");
          opt.value = String(i);
          opt.textContent = `Page ${i + 1} of ${state.pageCount}`;
          el.templatePageSelect.appendChild(opt);
        }
        el.pageSelectorWrap.classList.remove("hidden");
      } else {
        el.pageSelectorWrap.classList.add("hidden");
      }

      if (data.has_placeholder) {
        el.templateDiagBadge.textContent =
          data.diagnostics && data.diagnostics.span_split_detected
            ? "Split Span Recovered"
            : "Placeholder Verified";
      } else {
        el.templateDiagBadge.textContent = "Draw Name Area";
      }
      el.templatePreviewBox.classList.remove("hidden");

      // Load PDF.js document if applicable
      const isImageSource = ["png", "jpg", "jpeg", "webp"].includes(state.sourceFormat);
      if (!isImageSource && window.pdfjsLib && data.pdf_url) {
        try {
          window.pdfjsLib.GlobalWorkerOptions.workerSrc =
            "https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js";
          state.pdfDocProxy = await window.pdfjsLib.getDocument(data.pdf_url).promise;
        } catch (_) {
          state.pdfDocProxy = null;
        }
      }
      await renderTemplatePagePreview(0);

      if (data.diagnostics) {
        renderPdfDiagnostics(data.diagnostics, false);
      }
      renderOcrDiagnostics(data.ocr || null);

      if (state.requiresManualSelection) {
        showToast(`${modeLabel} loaded. Draw a box over the blank recipient-name area.`);
      } else {
        showToast(`Template "${data.filename}" validated successfully.`);
      }
    } catch (err) {
      const msg = err instanceof TypeError && /fetch/i.test(err.message)
        ? "Cannot connect to the Flask server (http://127.0.0.1:5000). Make sure python app.py or run.bat is running."
        : err.message;
      showToast(msg, "error");
    } finally {
      el.templateUploading.classList.add("hidden");
    }
  }

  async function removeTemplate() {
    if (state.templateId) {
      try {
        await fetch("/remove-template", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ template_id: state.templateId }),
        });
      } catch (_) {
        // Ignore network cleanup error
      }
    }
    state.templateId = null;
    state.templateFilename = null;
    state.pdfDocProxy = null;
    state.hasPlaceholder = false;
    state.requiresManualSelection = false;
    state.selectionBoxPdf = null;
    el.templateInfo.classList.add("hidden");
    el.templatePreviewBox.classList.add("hidden");
    el.pageSelectorWrap.classList.add("hidden");
    el.pdfPreviewCanvas.classList.add("hidden");
    el.templatePreviewImg.removeAttribute("src");
    el.liveSampleBox.classList.add("hidden");
    el.pdfDiagnosticBox.classList.add("hidden");
    el.ocrDiagnosticBox.classList.add("hidden");
    el.templateDropzone.classList.remove("hidden");
    el.sumTemplate.textContent = "None";
    showToast("Template removed.");
  }

  // --- Module B: Recipient Names ---
  function getManualLines() {
    return el.namesTextarea.value
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean);
  }

  function renderChips(container, names, limit = 60) {
    container.innerHTML = "";
    const slice = names.slice(0, limit);
    slice.forEach((name) => {
      const chip = document.createElement("span");
      chip.className = "chip";
      chip.textContent = name;
      container.appendChild(chip);
    });
    if (names.length > limit) {
      const more = document.createElement("span");
      more.className = "chip";
      more.textContent = `+${names.length - limit} more`;
      container.appendChild(more);
    }
  }

  function getCleanedImportedNames() {
    return (state.importedNames || []).map((s) => String(s).trim()).filter(Boolean);
  }

  function computeLocalCombinedRecipients() {
    const manualLines = getManualLines();
    const imported = getCleanedImportedNames();
    const seen = new Set();
    const unique = [];
    let duplicatesRemoved = 0;

    for (const raw of [...manualLines, ...imported]) {
      const cleaned = String(raw).trim();
      if (!cleaned) continue;
      if (seen.has(cleaned)) {
        duplicatesRemoved += 1;
      } else {
        seen.add(cleaned);
        unique.push(cleaned);
      }
    }
    return {
      manualCount: manualLines.length,
      importedCount: imported.length,
      unique,
      duplicatesRemoved,
    };
  }

  async function syncPreview(showSuccessToast = false) {
    const local = computeLocalCombinedRecipients();
    el.manualCount.textContent = String(local.manualCount);
    el.importedCount.textContent = String(local.importedCount);

    if (local.unique.length === 0) {
      state.validatedNames = [];
      state.duplicatesRemoved = 0;
      el.sumTotalNames.textContent = "0";
      el.sumDuplicates.textContent = "0";
      el.combinedPreviewBox.classList.add("hidden");
      el.previewStatsText.textContent = "Add names above or upload a recipient file to preview recipients.";
      return false;
    }

    // Immediately update shared validatedNames from latest local state
    state.validatedNames = local.unique;
    state.duplicatesRemoved = local.duplicatesRemoved;
    el.sumTotalNames.textContent = String(local.unique.length);
    el.sumDuplicates.textContent = String(local.duplicatesRemoved);

    if (local.importedCount > 0 && state.importedFilename) {
      el.importedFilename.textContent = state.importedFilename;
      el.importedBadge.textContent = `${local.importedCount} imported`;
      el.importedFileInfo.classList.remove("hidden");
      el.clearFileBtn.classList.remove("hidden");
      renderChips(el.importedPreviewList, getCleanedImportedNames(), 25);
    } else {
      el.importedFileInfo.classList.add("hidden");
      el.clearFileBtn.classList.add("hidden");
    }

    const combinedText = [...getManualLines(), ...getCleanedImportedNames()].join("\n");
    const formData = new FormData();
    formData.append("names_text", combinedText);

    try {
      const res = await fetch("/preview", { method: "POST", body: formData });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.error || "Recipient validation failed.");
      }

      state.validatedNames = data.names || local.unique;
      state.duplicatesRemoved = data.duplicates_removed ?? local.duplicatesRemoved;

      el.sumTotalNames.textContent = String(state.validatedNames.length);
      el.sumDuplicates.textContent = String(state.duplicatesRemoved);

      el.combinedCount.textContent = String(state.validatedNames.length);
      el.duplicatesBadge.textContent = `${state.duplicatesRemoved} duplicate(s) removed`;
      renderChips(el.combinedChips, state.validatedNames, 60);
      el.combinedPreviewBox.classList.remove("hidden");
      el.previewStatsText.textContent = `${state.validatedNames.length} unique recipient(s) ready for generation.`;

      if (showSuccessToast) {
        showToast(`Validated ${state.validatedNames.length} unique recipient(s).`);
      }
      return true;
    } catch (err) {
      showToast(err.message, "error");
      return false;
    }
  }

  function clearImportedFile(silent = false) {
    state.listFile = null;
    state.importedNames = [];
    state.importedFilename = null;
    state.reviewUploadId = null;
    el.recipientReviewPanel.classList.add("hidden");
    el.importedFileInfo.classList.add("hidden");
    el.clearFileBtn.classList.add("hidden");
    el.importedCount.textContent = "0";
    el.importedPreviewList.innerHTML = "";
    syncPreview(false);
    if (!silent) {
      showToast("Imported recipients cleared.");
    }
  }

  // --- Recipient Review Screen ---
  let reviewSyncTimer = null;

  function renderReviewEditableList() {
    const cleaned = getCleanedImportedNames();
    const seen = new Set();
    let dupCount = 0;
    cleaned.forEach((n) => {
      if (seen.has(n)) dupCount++;
      else seen.add(n);
    });
    const invalidCount = Math.max(0, state.importedNames.length - cleaned.length) + (state.reviewEmptyRows || 0);

    if (el.reviewTotalBadge) {
      el.reviewTotalBadge.textContent = `${state.importedNames.length} imported`;
    }
    el.reviewCountBadge.textContent = `${cleaned.length} valid`;
    el.reviewDupBadge.textContent = `${dupCount} duplicate(s)`;
    el.reviewDupBadge.classList.toggle("hidden", dupCount === 0);
    if (el.reviewEmptyBadge) {
      el.reviewEmptyBadge.textContent = `${invalidCount} empty`;
      el.reviewEmptyBadge.classList.toggle("hidden", invalidCount === 0);
    }

    const q = (state.reviewSearch || "").trim().toLowerCase();
    const filteredEntries = [];
    state.importedNames.forEach((nameVal, idx) => {
      if (!q || String(nameVal).toLowerCase().includes(q)) {
        filteredEntries.push({ nameVal, idx });
      }
    });

    const perPage = state.reviewPerPage || 50;
    const totalPages = Math.max(1, Math.ceil(filteredEntries.length / perPage));
    if (state.reviewPage > totalPages) state.reviewPage = totalPages;
    if (state.reviewPage < 1) state.reviewPage = 1;
    const startIdx = (state.reviewPage - 1) * perPage;
    const pageSlice = filteredEntries.slice(startIdx, startIdx + perPage);

    el.reviewEditableList.innerHTML = "";
    const frag = document.createDocumentFragment();
    pageSlice.forEach(({ nameVal, idx }) => {
      const row = document.createElement("div");
      row.className = "review-row";

      const num = document.createElement("span");
      num.className = "review-row-idx";
      num.textContent = String(idx + 1);

      const input = document.createElement("input");
      input.type = "text";
      input.className = "review-row-input";
      input.value = nameVal;
      input.addEventListener("input", () => {
        state.importedNames[idx] = input.value;
        const c = getCleanedImportedNames();
        el.reviewCountBadge.textContent = `${c.length} valid`;
        clearTimeout(reviewSyncTimer);
        reviewSyncTimer = setTimeout(() => syncPreview(false), 180);
      });

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "review-row-del";
      delBtn.textContent = "×";
      delBtn.title = "Remove recipient";
      delBtn.addEventListener("click", () => {
        state.importedNames.splice(idx, 1);
        renderReviewEditableList();
        syncPreview(false);
      });

      row.appendChild(num);
      row.appendChild(input);
      row.appendChild(delBtn);
      frag.appendChild(row);
    });
    el.reviewEditableList.appendChild(frag);

    if (el.reviewPagination) {
      const showPag = filteredEntries.length > perPage;
      el.reviewPagination.classList.toggle("hidden", !showPag);
      if (showPag) {
        el.reviewPageInfo.textContent = `Page ${state.reviewPage} of ${totalPages} (${filteredEntries.length} shown)`;
        el.reviewPrevPageBtn.disabled = state.reviewPage <= 1;
        el.reviewNextPageBtn.disabled = state.reviewPage >= totalPages;
      }
    }
  }

  function populateReviewSelectors(data) {
    let anySelector = false;

    if (data.sheets && data.sheets.length > 0) {
      el.reviewSheetSelect.innerHTML = "";
      data.sheets.forEach((sh) => {
        const opt = document.createElement("option");
        opt.value = sh;
        opt.textContent = sh;
        if (sh === data.selected_sheet) opt.selected = true;
        el.reviewSheetSelect.appendChild(opt);
      });
      el.reviewSheetWrap.classList.remove("hidden");
      anySelector = true;
    } else {
      el.reviewSheetWrap.classList.add("hidden");
    }

    if (data.columns && data.columns.length > 0) {
      el.reviewColumnSelect.innerHTML = "";
      data.columns.forEach((col) => {
        const opt = document.createElement("option");
        opt.value = String(col.index);
        opt.textContent = col.label;
        if (col.index === data.selected_column) opt.selected = true;
        el.reviewColumnSelect.appendChild(opt);
      });
      el.reviewColumnWrap.classList.remove("hidden");
      anySelector = true;
    } else {
      el.reviewColumnWrap.classList.add("hidden");
    }

    if (data.sources && data.sources.length > 0) {
      el.reviewSourceSelect.innerHTML = "";
      data.sources.forEach((src) => {
        const opt = document.createElement("option");
        opt.value = src;
        opt.textContent = src;
        if (src === data.selected_source) opt.selected = true;
        el.reviewSourceSelect.appendChild(opt);
      });
      el.reviewSourceWrap.classList.remove("hidden");
      anySelector = true;
    } else {
      el.reviewSourceWrap.classList.add("hidden");
    }

    if (data.fields && data.fields.length > 0) {
      el.reviewFieldSelect.innerHTML = "";
      data.fields.forEach((fld) => {
        const opt = document.createElement("option");
        opt.value = fld;
        opt.textContent = fld;
        if (fld === data.selected_field) opt.selected = true;
        el.reviewFieldSelect.appendChild(opt);
      });
      el.reviewFieldWrap.classList.remove("hidden");
      anySelector = true;
    } else {
      el.reviewFieldWrap.classList.add("hidden");
    }

    el.reviewSelectors.classList.toggle("hidden", !anySelector);
  }

  function openReviewPanel(data) {
    const extracted = (data.names || []).map((s) => String(s).trim()).filter(Boolean);
    if (extracted.length === 0) {
      showToast(`No valid recipient names were extracted from "${data.filename}".`, "error");
      return;
    }

    state.reviewUploadId = data.upload_id;
    state.reviewMeta = data;
    state.importedNames = [...extracted];
    state.importedFilename = data.filename;
    state.reviewPage = 1;
    state.reviewSearch = "";
    state.reviewEmptyRows = data.empty_rows || 0;
    if (el.reviewSearchInput) el.reviewSearchInput.value = "";

    let note = `Extracted ${extracted.length} name(s) from ${data.filename} (${(data.format || "").toUpperCase()})`;
    if (data.extraction_method === "ocr") {
      note += " via OCR — review and remove any non-name lines.";
    }
    el.reviewSubtext.textContent = note;

    populateReviewSelectors(data);
    renderReviewEditableList();
    el.recipientReviewPanel.classList.remove("hidden");
    syncPreview(false);
  }

  async function reextractWithOptions() {
    if (!state.reviewUploadId) return;
    const formData = new FormData();
    formData.append("upload_id", state.reviewUploadId);
    if (!el.reviewSheetWrap.classList.contains("hidden")) {
      formData.append("sheet", el.reviewSheetSelect.value);
    }
    if (!el.reviewColumnWrap.classList.contains("hidden")) {
      formData.append("column", el.reviewColumnSelect.value);
    }
    if (!el.reviewSourceWrap.classList.contains("hidden")) {
      formData.append("source", el.reviewSourceSelect.value);
    }
    if (!el.reviewFieldWrap.classList.contains("hidden")) {
      formData.append("json_field", el.reviewFieldSelect.value);
    }

    try {
      const res = await fetch("/extract-recipients", { method: "POST", body: formData });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Extraction failed.");
      openReviewPanel(data);
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  const RECIPIENT_EXTS = [".txt", ".csv", ".xlsx", ".xls", ".docx", ".pdf", ".json", ".png", ".jpg", ".jpeg"];

  async function handleListFile(file) {
    const lower = file.name.toLowerCase();
    if (!RECIPIENT_EXTS.some((ext) => lower.endsWith(ext))) {
      showToast("Unsupported recipient file format. Allowed: TXT, CSV, XLSX, XLS, DOCX, PDF, JSON, PNG, JPG, JPEG.", "error");
      return;
    }

    const formData = new FormData();
    formData.append("names_file", file);

    if (el.importUploadProgress) {
      el.importUploadProgress.classList.remove("hidden");
      el.importUploadText.textContent = `Uploading "${file.name}"...`;
      el.importUploadPercent.textContent = "0%";
      el.importUploadBar.style.width = "0%";
    }

    try {
      const data = await new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open("POST", "/extract-recipients", true);
        xhr.upload.onprogress = (ev) => {
          if (ev.lengthComputable && el.importUploadProgress) {
            const pct = Math.min(100, Math.round((ev.loaded / ev.total) * 100));
            el.importUploadPercent.textContent = `${pct}%`;
            el.importUploadBar.style.width = `${pct}%`;
            if (pct >= 100) {
              el.importUploadText.textContent = `Parsing recipients from "${file.name}"...`;
            }
          }
        };
        xhr.onload = () => {
          try {
            const parsed = JSON.parse(xhr.responseText || "{}");
            if (xhr.status >= 200 && xhr.status < 300) {
              resolve(parsed);
            } else {
              reject(new Error(parsed.error || "Failed to extract names from file."));
            }
          } catch (_) {
            reject(new Error("Invalid server response while parsing recipient file."));
          }
        };
        xhr.onerror = () => reject(new Error("Network error while uploading recipient file."));
        xhr.send(formData);
      });

      openReviewPanel(data);
      showToast(`Extracted ${data.count} record(s) from "${data.filename}". Please review and confirm.`);
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      if (el.importUploadProgress) {
        el.importUploadProgress.classList.add("hidden");
      }
    }
  }

  // --- Module C: Live Font Preview Gallery & Custom Font Upload ---
  async function loadFontFaceForEntry(font) {
    const family = `certfont_${font.id}`;
    if (state.loadedFontFamilies.has(family)) return;
    state.loadedFontFamilies.add(family);
    try {
      const face = new FontFace(family, `url("${font.file_url}")`);
      const loaded = await face.load();
      document.fonts.add(loaded);
    } catch (_) {
      // Ignore individual font load errors
    }
  }

  function selectFont(fontId, fontName) {
    state.selectedFontId = fontId;
    state.selectedFontName = fontName || "Auto (Template / Unicode Fallback)";
    el.selectedFontName.textContent = state.selectedFontName;
    el.clearSelectedFontBtn.classList.toggle("hidden", !fontId);
    renderFontGalleryCards();
    updateSelectionOverlayFromPdf();
  }

  function renderCategoryPills() {
    el.fontCategoryPills.innerHTML = "";
    const cats = ["All", ...state.fontCategories];
    cats.forEach((cat) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `cat-pill${state.activeFontCategory === cat ? " active" : ""}`;
      btn.textContent = cat;
      btn.addEventListener("click", () => {
        state.activeFontCategory = cat;
        renderCategoryPills();
        renderFontGalleryCards();
      });
      el.fontCategoryPills.appendChild(btn);
    });
  }

  function renderFontGalleryCards() {
    const sampleText = (el.gallerySampleInput.value || el.sampleNameInput.value || "Akshath CH").trim() || "Akshath CH";
    const lsVal = parseFloat(el.letterSpacingInput ? el.letterSpacingInput.value : "0") || 0;
    const filtered = state.activeFontCategory === "All"
      ? state.fonts
      : state.fonts.filter((f) => f.category === state.activeFontCategory);

    el.fontGalleryGrid.innerHTML = "";
    if (filtered.length === 0) {
      el.fontGalleryGrid.innerHTML = '<div class="gallery-loading">No fonts in this category.</div>';
      return;
    }

    filtered.forEach((font) => {
      loadFontFaceForEntry(font);
      const card = document.createElement("button");
      card.type = "button";
      const isSelected = state.selectedFontId === font.id;
      card.className = `font-card${isSelected ? " selected" : ""}`;
      card.dataset.fontId = font.id;

      const top = document.createElement("div");
      top.className = "font-card-top";
      const catSpan = document.createElement("span");
      catSpan.className = "font-card-cat";
      catSpan.textContent = font.category;
      top.appendChild(catSpan);

      if (isSelected) {
        const chk = document.createElement("span");
        chk.className = "font-card-check";
        chk.textContent = "✓ Selected";
        top.appendChild(chk);
      }

      const fontFam = `"certfont_${font.id}", sans-serif`;
      const weight = state.bold ? "700" : "400";
      const fStyle = state.italic ? "italic" : "normal";

      const heading = document.createElement("div");
      heading.className = "font-card-heading";
      heading.textContent = "CERTIFICATE OF ACHIEVEMENT";
      heading.style.fontFamily = fontFam;

      const preview = document.createElement("div");
      preview.className = "font-card-preview";
      preview.textContent = sampleText;
      preview.style.fontFamily = fontFam;
      preview.style.fontWeight = weight;
      preview.style.fontStyle = fStyle;
      preview.style.letterSpacing = `${lsVal}px`;

      const sentence = document.createElement("div");
      sentence.className = "font-card-sentence";
      sentence.textContent = "Presented in recognition of excellence.";
      sentence.style.fontFamily = fontFam;
      sentence.style.fontStyle = fStyle;

      const nameDiv = document.createElement("div");
      nameDiv.className = "font-card-name";
      nameDiv.textContent = font.name;

      card.appendChild(top);
      card.appendChild(heading);
      card.appendChild(preview);
      card.appendChild(sentence);
      card.appendChild(nameDiv);

      card.addEventListener("click", () => {
        selectFont(font.id, font.name);
      });

      el.fontGalleryGrid.appendChild(card);
    });
  }

  async function fetchFontCatalog() {
    try {
      const res = await fetch("/api/fonts");
      const data = await res.json();
      if (!res.ok) return;
      state.fonts = data.fonts || [];
      state.fontCategories = data.categories || [];
      renderCategoryPills();
      renderFontGalleryCards();
    } catch (_) {
      el.fontGalleryGrid.innerHTML = '<div class="gallery-loading">Could not load font gallery.</div>';
    }
  }

  async function handleFontFile(file) {
    const lower = file.name.toLowerCase();
    if (![".ttf", ".otf", ".woff", ".woff2"].some((ext) => lower.endsWith(ext))) {
      showToast("Unsupported font format. Please upload a .ttf, .otf, .woff, or .woff2 file.", "error");
      return;
    }

    const formData = new FormData();
    formData.append("font", file);

    try {
      const res = await fetch("/upload-font", { method: "POST", body: formData });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.error || "Failed to upload custom font.");
      }

      state.fontFile = file;
      el.fontFilename.textContent = data.filename || file.name;
      el.fontMetaDetails.textContent = `${data.size_formatted || formatBytes(file.size)} · Added to Gallery`;
      el.fontInfo.classList.remove("hidden");
      el.fontDropzone.classList.add("hidden");

      state.fonts.unshift(data);
      if (!state.fontCategories.includes("Custom Uploaded")) {
        state.fontCategories.push("Custom Uploaded");
      }
      await loadFontFaceForEntry(data);
      renderCategoryPills();
      selectFont(data.id, data.name);
      showToast(`Custom font "${data.name}" added to gallery and selected.`);
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function removeFont() {
    state.fontFile = null;
    el.fontInfo.classList.add("hidden");
    el.fontDropzone.classList.remove("hidden");
    selectFont(null, null);
    showToast("Custom font removed.");
  }

  // --- Module E & F: Generation & Progress ---
  function resetResultUI() {
    el.resultsSection.classList.add("hidden");
    el.failuresBox.classList.add("hidden");
    el.failuresList.innerHTML = "";
    el.downloadSection.classList.add("hidden");
    el.sumGenerated.textContent = "0";
    el.sumFailed.textContent = "0";
  }

  async function startGeneration() {
    if (state.isGenerating) return;

    if (!state.templateId) {
      showToast("Please upload a valid PDF certificate template first.", "error");
      return;
    }

    if (!state.hasPlaceholder && !state.selectionBoxPdf) {
      showToast("Please draw a selection box over the blank recipient-name area on the preview.", "error");
      return;
    }

    const local = computeLocalCombinedRecipients();
    if (local.unique.length === 0) {
      showToast("Please enter or import at least one valid recipient name.", "error");
      return;
    }

    const previewOk = await syncPreview(false);
    if (!previewOk || state.validatedNames.length === 0) {
      return;
    }

    await runGenerationWithNames(state.validatedNames);
  }

  const STAGE_ORDER = [
    "preparing_template",
    "loading_fonts",
    "generating",
    "creating_zip",
    "preparing_download",
  ];

  const STAGE_LABELS = {
    preparing_template: "Preparing template...",
    loading_fonts: "Loading fonts...",
    generating: "Generating certificates...",
    creating_zip: "Creating ZIP archive...",
    preparing_download: "Preparing download...",
    completed: "Generation Complete",
    cancelled: "Generation Cancelled",
    failed: "Generation Failed",
  };

  function updateProgressStages(currentStage) {
    if (!el.progressStages) return;
    const pills = el.progressStages.querySelectorAll(".stage-pill");
    const activeIdx = STAGE_ORDER.indexOf(currentStage);
    const allDone = currentStage === "completed";
    pills.forEach((pill) => {
      const st = pill.getAttribute("data-stage");
      const idx = STAGE_ORDER.indexOf(st);
      pill.classList.remove("is-active", "is-done");
      if (allDone || (activeIdx >= 0 && idx < activeIdx)) {
        pill.classList.add("is-done");
      } else if (idx === activeIdx) {
        pill.classList.add("is-active");
      }
    });
  }

  function startElapsedTimer() {
    stopElapsedTimer();
    state.genStartTime = performance.now();
    if (el.progressElapsed) el.progressElapsed.textContent = "0.0s";
    state.elapsedTimer = setInterval(() => {
      if (el.progressElapsed) {
        const secs = (performance.now() - state.genStartTime) / 1000;
        el.progressElapsed.textContent = `${secs.toFixed(1)}s`;
      }
    }, 200);
  }

  function stopElapsedTimer() {
    if (state.elapsedTimer) {
      clearInterval(state.elapsedTimer);
      state.elapsedTimer = null;
    }
  }

  function applyProgressSnapshot(data) {
    const total = Math.max(1, data.total || 1);
    const processed = Math.min(total, data.processed || 0);
    const remaining = Math.max(0, total - processed);
    const pct = data.status === "completed" ? 100 : Math.min(100, Math.round((processed / total) * 100));

    el.progressBar.style.width = `${pct}%`;
    el.progressPercent.textContent = `${pct}%`;
    const stageKey = data.status === "completed" ? "completed" : (data.stage || "generating");
    el.progressStatusText.textContent = STAGE_LABELS[stageKey] || "Generating certificates...";
    updateProgressStages(stageKey);

    const namePart = data.current_name ? ` · ${data.current_name}` : "";
    el.progressDetail.textContent = `${processed} / ${data.total} completed · ${remaining} remaining${namePart}`;
    el.sumGenerated.textContent = String(data.generated_count || 0);
    el.sumFailed.textContent = String(data.failed_count || 0);
  }

  function endGenerationControls() {
    stopElapsedTimer();
    state.isGenerating = false;
    state.activeJobId = null;
    el.generateBtn.disabled = false;
    el.generateBtn.querySelector(".btn-label").textContent = "Generate Certificates";
    if (el.cancelGenBtn) {
      el.cancelGenBtn.disabled = false;
      el.cancelGenBtn.classList.add("hidden");
    }
  }

  async function runGenerationWithNames(namesToGenerate) {
    if (state.isGenerating) return;
    if (!namesToGenerate || namesToGenerate.length === 0) {
      showToast("No recipient names to generate.", "error");
      return;
    }

    state.isGenerating = true;
    state.cancelRequested = false;
    state.activeJobId = null;
    el.generateBtn.disabled = true;
    el.generateBtn.querySelector(".btn-label").textContent = "Generating...";
    resetResultUI();

    el.progressSection.classList.remove("hidden");
    el.progressBar.style.width = "0%";
    el.progressPercent.textContent = "0%";
    el.progressStatusText.textContent = "Preparing template...";
    el.progressDetail.textContent = `0 / ${namesToGenerate.length} completed · ${namesToGenerate.length} remaining`;
    updateProgressStages("preparing_template");
    if (el.cancelGenBtn) {
      el.cancelGenBtn.disabled = false;
      el.cancelGenBtn.classList.remove("hidden");
    }
    startElapsedTimer();

    const formData = new FormData();
    formData.append("template_id", state.templateId);
    formData.append("names_json", JSON.stringify(namesToGenerate));
    formData.append("filename_prefix", el.filenamePrefix.value.trim() || "certificate");
    formData.append("preserve_style", el.preserveStyleCheck.checked ? "true" : "false");
    formData.append("auto_fit", el.autoFitCheck.checked ? "true" : "false");
    formData.append("text_color", el.textColorInput.value || "#1A1A1A");
    formData.append("alignment", el.alignmentSelect.value || "center");
    formData.append("bold", state.bold ? "true" : "false");
    formData.append("italic", state.italic ? "true" : "false");
    formData.append("letter_spacing", el.letterSpacingInput ? (el.letterSpacingInput.value || "0") : "0");
    if (state.selectedFontId) {
      formData.append("font_id", state.selectedFontId);
    }
    const useChunked = namesToGenerate.length > 25;
    formData.append("chunked", useChunked ? "true" : "false");
    formData.append("async", useChunked ? "false" : "true");

    if (state.selectionBoxPdf) {
      formData.append("selection_box", JSON.stringify(state.selectionBoxPdf));
    }
    const sizeOverride = el.fontSizeOverride.value.trim();
    if (sizeOverride) {
      formData.append("font_size_override", sizeOverride);
    }
    if (state.fontFile) {
      formData.append("font", state.fontFile);
    }

    try {
      const res = await fetch("/generate", { method: "POST", body: formData });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.error || "Failed to start certificate generation.");
      }

      state.activeJobId = data.job_id;
      applyProgressSnapshot(data);

      if (data.status === "completed" || data.status === "cancelled" || data.status === "failed") {
        endGenerationControls();
        finishGenerationUI(data);
      } else if (data.chunked) {
        await runChunkedBatches(data.job_id);
      } else {
        pollJobProgress(data.job_id);
      }
    } catch (err) {
      endGenerationControls();
      el.progressSection.classList.add("hidden");
      showToast(err.message, "error");
    }
  }

  async function runChunkedBatches(jobId) {
    try {
      while (!state.cancelRequested) {
        const res = await fetch(`/generate-batch/${jobId}`, { method: "POST" });
        const data = await res.json();
        if (!res.ok) {
          throw new Error(data.error || "Batch generation step failed.");
        }
        applyProgressSnapshot(data);
        if (data.status === "completed" || data.status === "cancelled" || data.status === "failed") {
          endGenerationControls();
          finishGenerationUI(data);
          return;
        }
      }
      // Cancelled locally while loop was running
      const cancelRes = await fetch(`/cancel/${jobId}`, { method: "POST" });
      const cancelData = await cancelRes.json().catch(() => ({ status: "cancelled", generated_count: 0 }));
      applyProgressSnapshot(cancelData);
      endGenerationControls();
      finishGenerationUI(cancelData);
    } catch (err) {
      endGenerationControls();
      showToast(err.message, "error");
    }
  }

  function pollJobProgress(jobId) {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
    }

    const check = async () => {
      try {
        const res = await fetch(`/progress/${jobId}`);
        const data = await res.json();
        if (!res.ok) {
          throw new Error(data.error || "Error checking generation progress.");
        }

        applyProgressSnapshot(data);

        if (data.status === "completed" || data.status === "failed" || data.status === "cancelled") {
          clearInterval(state.pollTimer);
          state.pollTimer = null;
          endGenerationControls();
          finishGenerationUI(data);
        }
      } catch (err) {
        clearInterval(state.pollTimer);
        state.pollTimer = null;
        endGenerationControls();
        showToast(err.message, "error");
      }
    };

    check();
    state.pollTimer = setInterval(check, 250);
  }

  function finishGenerationUI(data) {
    el.resultsSection.classList.remove("hidden");
    state.lastFailedNames = (data.failures || []).map((f) => f.name).filter(Boolean);

    if (data.status === "cancelled") {
      el.resultBanner.classList.add("has-errors");
      el.resultSummaryText.textContent = `Generation cancelled (${data.generated_count || 0} processed before cancellation).`;
      showToast("Certificate generation cancelled.", "error");
      return;
    }

    if (data.status === "completed" && data.generated_count > 0) {
      el.resultBanner.classList.toggle("has-errors", data.failed_count > 0);
      el.resultSummaryText.textContent = `Successfully generated ${data.generated_count} certificate(s)` +
        (data.failed_count > 0 ? ` (${data.failed_count} failed).` : ".");

      if (data.failures && data.failures.length > 0) {
        el.failuresBox.classList.remove("hidden");
        el.failuresList.innerHTML = "";
        data.failures.forEach((f) => {
          const li = document.createElement("li");
          li.textContent = `${f.name}: ${f.error}`;
          el.failuresList.appendChild(li);
        });
      }

      el.downloadZipBtn.href = data.download_url;
      el.downloadMetaNote.textContent = `Archive size: ${data.zip_size_formatted} · Stored securely per retention policy.`;
      el.downloadSection.classList.remove("hidden");

      const indiv = data.individual_pdfs || [];
      const indivTotal = data.individual_pdfs_total ?? indiv.length;
      state.indivJobId = data.job_id || null;
      state.indivPage = 1;
      state.indivTotal = indivTotal;

      if (indivTotal > 0) {
        el.individualPdfsCount.textContent = String(indivTotal);
        renderIndividualPdfRows(indiv, 1, Math.max(1, Math.ceil(indivTotal / 50)), indivTotal);
        el.individualPdfsBox.classList.remove("hidden");
      } else {
        el.individualPdfsBox.classList.add("hidden");
      }

      showToast(`${data.generated_count} certificate(s) ready to download!`);
    } else {
      el.resultBanner.classList.add("has-errors");
      el.resultSummaryText.textContent = data.error || "No certificates could be generated.";
      showToast(el.resultSummaryText.textContent, "error");
    }
  }

  // Event Bindings
  bindDropzone(el.templateDropzone, el.templateFileInput, handleTemplateFile);
  el.replaceTemplateBtn.addEventListener("click", () => el.templateFileInput.click());
  el.removeTemplateBtn.addEventListener("click", removeTemplate);

  bindDropzone(el.listDropzone, el.listFileInput, handleListFile);
  el.clearFileBtn.addEventListener("click", () => clearImportedFile(false));

  el.namesTextarea.addEventListener("input", () => {
    const lines = getManualLines();
    el.manualCount.textContent = String(lines.length);
    clearTimeout(state.previewDebounce);
    state.previewDebounce = setTimeout(() => {
      syncPreview(false);
    }, 350);
  });

  el.clearTextBtn.addEventListener("click", () => {
    el.namesTextarea.value = "";
    el.manualCount.textContent = "0";
    syncPreview(false);
    showToast("Text area cleared.");
  });

  el.validateListBtn.addEventListener("click", () => syncPreview(true));

  bindDropzone(el.fontDropzone, el.fontFileInput, handleFontFile);
  el.removeFontBtn.addEventListener("click", removeFont);

  el.resetSelectionBtn.addEventListener("click", () => {
    state.selectionBoxPdf = null;
    el.liveSampleBox.classList.add("hidden");
    updateSelectionOverlayFromPdf();
  });

  el.useOcrBoxBtn.addEventListener("click", () => {
    if (state.ocrSuggestedBox) {
      state.selectionBoxPdf = { ...state.ocrSuggestedBox };
      updateSelectionOverlayFromPdf();
      showToast("Applied OCR-detected placeholder area.");
    }
  });

  el.renderLivePreviewBtn.addEventListener("click", renderBackendLivePreview);
  el.closeLivePreviewBtn.addEventListener("click", () => {
    el.liveSampleBox.classList.add("hidden");
  });

  el.textColorInput.addEventListener("input", () => {
    el.textColorHex.textContent = el.textColorInput.value.toUpperCase();
    updateSelectionOverlayFromPdf();
  });
  el.alignmentSelect.addEventListener("change", updateSelectionOverlayFromPdf);
  el.sampleNameInput.addEventListener("input", () => {
    el.gallerySampleInput.value = el.sampleNameInput.value;
    renderFontGalleryCards();
    updateSelectionOverlayFromPdf();
  });
  el.gallerySampleInput.addEventListener("input", () => {
    el.sampleNameInput.value = el.gallerySampleInput.value;
    renderFontGalleryCards();
    updateSelectionOverlayFromPdf();
  });
  el.clearSelectedFontBtn.addEventListener("click", () => selectFont(null, null));

  el.boldToggleBtn.addEventListener("click", () => {
    state.bold = !state.bold;
    el.boldToggleBtn.classList.toggle("active", state.bold);
    el.boldToggleBtn.setAttribute("aria-pressed", String(state.bold));
    renderFontGalleryCards();
    updateSelectionOverlayFromPdf();
  });

  el.italicToggleBtn.addEventListener("click", () => {
    state.italic = !state.italic;
    el.italicToggleBtn.classList.toggle("active", state.italic);
    el.italicToggleBtn.setAttribute("aria-pressed", String(state.italic));
    renderFontGalleryCards();
    updateSelectionOverlayFromPdf();
  });

  el.fontSizeOverride.addEventListener("input", updateSelectionOverlayFromPdf);
  if (el.letterSpacingInput) {
    el.letterSpacingInput.addEventListener("input", () => {
      renderFontGalleryCards();
      updateSelectionOverlayFromPdf();
    });
  }

  // Page selector for multi-page templates
  el.templatePageSelect.addEventListener("change", () => {
    const idx = parseInt(el.templatePageSelect.value, 10) || 0;
    state.selectionBoxPdf = null;
    renderTemplatePagePreview(idx);
  });

  // Review panel controls
  el.reviewSheetSelect.addEventListener("change", reextractWithOptions);
  el.reviewColumnSelect.addEventListener("change", reextractWithOptions);
  el.reviewSourceSelect.addEventListener("change", reextractWithOptions);
  el.reviewFieldSelect.addEventListener("change", reextractWithOptions);

  el.reviewAddBtn.addEventListener("click", () => {
    const val = el.reviewAddInput.value.trim();
    if (!val) return;
    state.importedNames.push(val);
    el.reviewAddInput.value = "";
    renderReviewEditableList();
    syncPreview(false);
  });

  el.reviewAddInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      el.reviewAddBtn.click();
    }
  });

  el.reviewCancelBtn.addEventListener("click", () => {
    clearImportedFile(true);
    showToast("Imported file cancelled.");
  });

  el.reviewConfirmBtn.addEventListener("click", () => {
    const confirmed = getCleanedImportedNames();
    if (confirmed.length === 0) {
      showToast("Please keep at least one valid recipient name.", "error");
      return;
    }
    state.importedNames = confirmed;
    el.recipientReviewPanel.classList.add("hidden");
    syncPreview(true);
  });

  function renderIndividualPdfRows(items, page, totalPages, total) {
    el.individualPdfsList.innerHTML = "";
    const frag = document.createDocumentFragment();
    items.forEach((item) => {
      const row = document.createElement("div");
      row.className = "indiv-pdf-row";
      const nameSpan = document.createElement("span");
      nameSpan.className = "indiv-pdf-name";
      nameSpan.textContent = item.name;
      const link = document.createElement("a");
      link.href = item.url;
      link.className = "btn btn-ghost btn-xs";
      link.setAttribute("download", item.filename);
      link.textContent = "PDF";
      row.appendChild(nameSpan);
      row.appendChild(link);
      frag.appendChild(row);
    });
    el.individualPdfsList.appendChild(frag);
    if (el.individualPdfsPagination) {
      const showPag = total > 50;
      el.individualPdfsPagination.classList.toggle("hidden", !showPag);
      if (showPag) {
        el.indivPageInfo.textContent = `Page ${page} of ${totalPages} (${total} files)`;
        el.indivPrevPageBtn.disabled = page <= 1;
        el.indivNextPageBtn.disabled = page >= totalPages;
      }
    }
  }

  async function loadIndividualPdfPage(page) {
    if (!state.indivJobId) return;
    try {
      const res = await fetch(`/job/${state.indivJobId}/files?page=${page}&per_page=50`);
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Failed to load PDF page.");
      state.indivPage = data.page;
      state.indivTotal = data.total;
      renderIndividualPdfRows(data.items || [], data.page, data.total_pages, data.total);
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  fetchFontCatalog();
  initInteractiveSelection();
  el.generateBtn.addEventListener("click", startGeneration);

  if (el.reviewSearchInput) {
    el.reviewSearchInput.addEventListener("input", () => {
      state.reviewSearch = el.reviewSearchInput.value;
      state.reviewPage = 1;
      renderReviewEditableList();
    });
  }
  if (el.reviewDedupBtn) {
    el.reviewDedupBtn.addEventListener("click", () => {
      const seen = new Set();
      const deduped = [];
      let removed = 0;
      state.importedNames.forEach((raw) => {
        const cleaned = String(raw).trim();
        if (!cleaned) return;
        const key = cleaned.toLowerCase();
        if (seen.has(key)) {
          removed++;
        } else {
          seen.add(key);
          deduped.push(cleaned);
        }
      });
      state.importedNames = deduped;
      state.reviewPage = 1;
      renderReviewEditableList();
      syncPreview(false);
      showToast(removed > 0 ? `Removed ${removed} duplicate(s).` : "No duplicates found.");
    });
  }
  if (el.reviewClearBtn) {
    el.reviewClearBtn.addEventListener("click", () => {
      clearImportedFile(false);
    });
  }
  if (el.reviewPrevPageBtn) {
    el.reviewPrevPageBtn.addEventListener("click", () => {
      if (state.reviewPage > 1) {
        state.reviewPage -= 1;
        renderReviewEditableList();
      }
    });
  }
  if (el.reviewNextPageBtn) {
    el.reviewNextPageBtn.addEventListener("click", () => {
      state.reviewPage += 1;
      renderReviewEditableList();
    });
  }
  if (el.indivPrevPageBtn) {
    el.indivPrevPageBtn.addEventListener("click", () => {
      if (state.indivPage > 1) loadIndividualPdfPage(state.indivPage - 1);
    });
  }
  if (el.indivNextPageBtn) {
    el.indivNextPageBtn.addEventListener("click", () => {
      loadIndividualPdfPage(state.indivPage + 1);
    });
  }
  if (el.cancelGenBtn) {
    el.cancelGenBtn.addEventListener("click", async () => {
      if (!state.isGenerating) return;
      state.cancelRequested = true;
      el.cancelGenBtn.disabled = true;
      el.progressStatusText.textContent = "Cancelling generation...";
      if (state.activeJobId) {
        try {
          await fetch(`/cancel/${state.activeJobId}`, { method: "POST" });
        } catch (_) {
          // Loop or poller will pick up cancellation
        }
      }
    });
  }
  if (el.retryFailedBtn) {
    el.retryFailedBtn.addEventListener("click", () => {
      if (!state.isGenerating && state.lastFailedNames.length > 0) {
        runGenerationWithNames(state.lastFailedNames);
      }
    });
  }
})();
