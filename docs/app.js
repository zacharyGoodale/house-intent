/* Synced hero puck (intro -> infinite LED loop) + materializing 3D glass terminal pane + section loops */
(() => {
  'use strict';

  // Always start cleanly at the top on reload (prevent browser scroll-restoration jumping into section 2)
  if ('scrollRestoration' in history) {
    history.scrollRestoration = 'manual';
  }
  const navEntry = performance.getEntriesByType && performance.getEntriesByType('navigation')[0];
  if (navEntry && navEntry.type === 'reload') {
    if (window.location.hash) {
      history.replaceState(null, '', window.location.pathname + window.location.search);
    }
    window.scrollTo(0, 0);
  } else if (!window.location.hash || window.location.hash === '#top') {
    window.scrollTo(0, 0);
  }

  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const heroStage = document.getElementById('hero-stage');
  const heroPuck = document.getElementById('hero-puck');
  const puckIntro = document.getElementById('hero-puck-intro');
  const puckLoop = document.getElementById('hero-puck-loop');
  const termVideo = document.getElementById('hero-term');
  const glassPane = document.getElementById('hero-glass-pane');

  // Exact timestamp when Voice PE blue LED ring ignites and speech starts typing
  const WAKE_TIME_S = 0.78;

  if (heroStage && heroPuck && puckIntro && puckLoop && termVideo) {
    puckLoop.loop = true;

    if (reducedMotion) {
      [puckIntro, puckLoop, termVideo].forEach((v) => {
        v.removeAttribute('autoplay');
        v.pause();
      });
      heroPuck.classList.add('is-looping');
      heroStage.classList.add('is-awake');
      termVideo.addEventListener('loadedmetadata', () => {
        if (Number.isFinite(termVideo.duration) && termVideo.duration > 0) {
          termVideo.currentTime = Math.max(0, termVideo.duration - 0.05);
        }
      }, { once: true });
    } else {
      let handedOff = false;
      let awake = false;
      let wakeTimer = null;

      const materializePane = () => {
        if (awake) return;
        awake = true;
        heroStage.classList.add('is-awake');
        clearTimeout(wakeTimer);
        wakeTimer = setTimeout(() => {
          heroStage.classList.add('is-interactive');
        }, 720);
      };

      const switchToLoop = () => {
        if (handedOff) return;
        handedOff = true;
        materializePane();
        puckLoop.loop = true;
        heroPuck.classList.add('is-looping');
        puckLoop.currentTime = 0;
        puckLoop.play().catch(() => {});
      };

      const startSyncedIntro = () => {
        handedOff = false;
        awake = false;
        clearTimeout(wakeTimer);
        heroStage.classList.remove('is-awake', 'is-interactive');
        if (glassPane) glassPane.style.transform = '';
        heroPuck.classList.remove('is-looping');
        puckIntro.currentTime = 0;
        termVideo.currentTime = 0;
        Promise.all([
          puckIntro.play().catch(() => {}),
          termVideo.play().catch(() => {}),
        ]);
      };

      // High-frequency 60fps check so glass pane materializes on the exact frame the LED ring lights up
      const watchWake = () => {
        if (!awake && !puckIntro.paused && puckIntro.currentTime >= WAKE_TIME_S) {
          materializePane();
        }
        if (!handedOff && Number.isFinite(puckIntro.duration) && puckIntro.duration > 0) {
          if (puckIntro.currentTime >= puckIntro.duration - 0.06) {
            switchToLoop();
          }
        }
        requestAnimationFrame(watchWake);
      };
      requestAnimationFrame(watchWake);

      // Keep loop video natively warm underneath so handoff is instantaneous
      puckLoop.play().catch(() => {});

      let syncedStart = false;
      const tryInitialSync = () => {
        if (syncedStart) return;
        if (puckIntro.readyState >= 2 && termVideo.readyState >= 2) {
          syncedStart = true;
          startSyncedIntro();
        }
      };
      puckIntro.addEventListener('canplay', tryInitialSync, { once: true });
      termVideo.addEventListener('canplay', tryInitialSync, { once: true });
      tryInitialSync();

      // Keep puck and terminal tightly locked during the intro
      puckIntro.addEventListener('timeupdate', () => {
        if (!handedOff && !termVideo.ended && Math.abs(puckIntro.currentTime - termVideo.currentTime) > 0.12) {
          termVideo.currentTime = puckIntro.currentTime;
        }
      });

      puckIntro.addEventListener('ended', switchToLoop);

      // Safety net so LED loop never stops
      puckLoop.addEventListener('ended', () => {
        puckLoop.currentTime = 0;
        puckLoop.play().catch(() => {});
      });

      // Click anywhere on puck or glass pane to replay from unlit -> wake -> materialize
      [puckLoop, puckIntro, termVideo].forEach((el) => {
        el.addEventListener('click', () => startSyncedIntro());
      });
    }
  }

  // Subtle interactive 3D glass tilt on desktop pointer movement (only once materialized)
  if (heroStage && glassPane && !reducedMotion) {
    heroStage.addEventListener('pointermove', (e) => {
      if (window.innerWidth <= 680 || !heroStage.classList.contains('is-interactive')) return;
      const r = heroStage.getBoundingClientRect();
      const nx = (e.clientX - r.left) / r.width - 0.5;
      const ny = (e.clientY - r.top) / r.height - 0.5;
      const ry = (-24 + nx * 4.5).toFixed(2);
      const rx = (6 - ny * 3.5).toFixed(2);
      glassPane.style.transform = `rotateY(${ry}deg) rotateX(${rx}deg) rotateZ(-0.5deg) scale(0.88)`;
    }, { passive: true });

    heroStage.addEventListener('pointerleave', () => {
      if (window.innerWidth <= 680 || !heroStage.classList.contains('is-interactive')) return;
      glassPane.style.transform = 'rotateY(-24deg) rotateX(6deg) rotateZ(-0.5deg) scale(0.88)';
    });
  }

  // Standard looping section videos (cascade & mcp)
  const sectionVideos = Array.from(document.querySelectorAll('.feature-media .demo-video'));
  sectionVideos.forEach((video) => {
    video.dataset.userPaused = 'false';
    if (reducedMotion) {
      video.removeAttribute('autoplay');
      video.pause();
    }
    video.addEventListener('click', () => {
      if (video.paused) {
        video.dataset.userPaused = 'false';
        video.play().catch(() => {});
      } else {
        video.dataset.userPaused = 'true';
        video.pause();
      }
    });
  });

  if (!reducedMotion && 'IntersectionObserver' in window) {
    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          const video = entry.target;
          if (video.dataset.userPaused === 'true') return;
          if (entry.isIntersecting) video.play().catch(() => {});
          else video.pause();
        });
      },
      { threshold: 0.25 }
    );
    sectionVideos.forEach((v) => observer.observe(v));
  }

  // Auto-cycling Local <-> Cloud schematic (pauses off-screen, on hover, or briefly after manual selection)
  const pipelineDiagram = document.getElementById('pipeline-diagram');
  if (pipelineDiagram) {
    const CYCLE_MS = 3800;
    const MANUAL_PAUSE_MS = 9000;
    const buttons = Array.from(pipelineDiagram.querySelectorAll('[data-pipeline-mode]'));
    const swappableNodes = Array.from(pipelineDiagram.querySelectorAll('.pipeline-node-swappable'));
    let cycleTimer = null;
    let pulseTimer = null;
    let isVisible = false;
    let isHovered = false;
    let pausedUntil = 0;

    const setMode = (mode, pulse = true) => {
      if (mode !== 'local' && mode !== 'cloud') return;
      if (pipelineDiagram.dataset.mode === mode) return;
      pipelineDiagram.dataset.mode = mode;

      buttons.forEach((btn) => {
        const active = btn.dataset.pipelineMode === mode;
        btn.classList.toggle('is-active', active);
        btn.setAttribute('aria-pressed', active ? 'true' : 'false');
      });

      if (pulse && !reducedMotion) {
        clearTimeout(pulseTimer);
        swappableNodes.forEach((n) => n.classList.add('is-pulsing'));
        pulseTimer = setTimeout(() => {
          swappableNodes.forEach((n) => n.classList.remove('is-pulsing'));
        }, 520);
      }
    };

    const scheduleNext = (delay = CYCLE_MS) => {
      clearTimeout(cycleTimer);
      if (reducedMotion || !isVisible || isHovered) return;
      const wait = Math.max(delay, pausedUntil - Date.now());
      cycleTimer = setTimeout(() => {
        if (!isVisible || isHovered) return;
        const next = pipelineDiagram.dataset.mode === 'local' ? 'cloud' : 'local';
        setMode(next, true);
        scheduleNext(CYCLE_MS);
      }, wait);
    };

    buttons.forEach((btn) => {
      btn.addEventListener('click', () => {
        pausedUntil = Date.now() + MANUAL_PAUSE_MS;
        setMode(btn.dataset.pipelineMode, true);
        scheduleNext(MANUAL_PAUSE_MS);
      });
    });

    if (!reducedMotion) {
      pipelineDiagram.addEventListener('pointerenter', () => {
        isHovered = true;
        clearTimeout(cycleTimer);
      });

      pipelineDiagram.addEventListener('pointerleave', () => {
        isHovered = false;
        scheduleNext(CYCLE_MS);
      });

      if ('IntersectionObserver' in window) {
        const pipeObserver = new IntersectionObserver(
          (entries) => {
            isVisible = entries.some((entry) => entry.isIntersecting);
            if (isVisible) scheduleNext(2200);
            else clearTimeout(cycleTimer);
          },
          { threshold: 0.35 }
        );
        pipeObserver.observe(pipelineDiagram);
      } else {
        isVisible = true;
        scheduleNext(2200);
      }
    }
  }
})();
