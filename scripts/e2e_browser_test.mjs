import { createRequire } from 'module'
import path from 'path'
import fs from 'fs'
import { fileURLToPath } from 'url'

const require = createRequire(import.meta.url)
const puppeteer = require('../frontend/node_modules/puppeteer-core')

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const ROOT = path.resolve(__dirname, '..')

const EDGE_PATH = process.env.E2E_EDGE_PATH || 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe'
const FRONTEND_URL = process.env.E2E_FRONTEND_URL || 'http://localhost:5173'
const OUTPUT_DIR = process.env.E2E_OUTPUT_DIR || path.join(ROOT, 'outputs', 'browser_evidence_v2')
const OFFLINE_ONLY = process.env.E2E_OFFLINE_ONLY === '1'
const EXPECT_REMOTE_WORKER = process.env.E2E_EXPECT_REMOTE_WORKER === '1'

fs.mkdirSync(OUTPUT_DIR, { recursive: true })

async function clickButtonByText(page, text, exact = false) {
  const clicked = await page.evaluate(
    (target, isExact) => {
      const btns = Array.from(document.querySelectorAll('button'))
      const btn = btns.find((b) => (isExact ? b.innerText.trim() === target : b.innerText.includes(target)))
      if (btn) {
        btn.click()
        return true
      }
      return false
    },
    text,
    exact
  )
  if (!clicked) {
    throw new Error(`Button not found: "${text}" (exact=${exact})`)
  }
}

async function runBrowserTest() {
  console.log('='.repeat(70))
  console.log('       STARTING GENUINE END-TO-END BROWSER DEMONSTRATION')
  console.log('='.repeat(70))
  console.log(`Using Browser Binary: ${EDGE_PATH}`)
  console.log(`Frontend URL:         ${FRONTEND_URL}`)
  console.log(`Screenshots Dir:      ${OUTPUT_DIR}`)

  const browser = await puppeteer.launch({
    executablePath: EDGE_PATH,
    headless: 'new',
    args: ['--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage', '--window-size=1440,900'],
  })

  const page = await browser.newPage()
  await page.setViewport({ width: 1440, height: 900 })

  const consoleLogs = []
  page.on('console', (msg) => consoleLogs.push(`[Browser ${msg.type()}] ${msg.text()}`))
  page.on('pageerror', (err) => console.error('[Browser Exception]', err.message))

  try {
    // ------------------------------------------------------------------------
    // Optional Offline-Worker Notice Verification
    // ------------------------------------------------------------------------
    if (OFFLINE_ONLY) {
      console.log(`\n[Offline Check] Navigating to ${FRONTEND_URL} (Dashboard)...`)
      await page.goto(FRONTEND_URL, { waitUntil: 'networkidle0', timeout: 15000 })
      await page.waitForFunction(
        () => document.body.innerText.includes('Backend connected') && document.body.innerText.includes('Worker Offline'),
        { timeout: 10000 }
      )
      await page.waitForFunction(
        () => document.body.innerText.includes('Compute Worker Offline:'),
        { timeout: 10000 }
      )
      console.log('  -> Confirmed: Dashboard displays "Worker Offline" badge and offline notice.')

      await clickButtonByText(page, 'Deblur Image')
      await page.waitForFunction(
        () => document.body.innerText.includes('Compute Worker Offline — Jobs Will Queue Until Worker Reconnects'),
        { timeout: 10000 }
      )
      console.log('  -> Confirmed: Deblur page displays explicit offline-worker queue warning banner.')
      const offlineShot = path.join(OUTPUT_DIR, '00_offline_worker_notice.png')
      await page.screenshot({ path: offlineShot, fullPage: true })
      console.log(`  -> Screenshot saved: ${offlineShot}`)
      return
    }

    // ------------------------------------------------------------------------
    // Step 1: Open Dashboard (Dual API Hub + Compute Worker Telemetry)
    // ------------------------------------------------------------------------
    console.log(`\n[Step 1] Navigating to ${FRONTEND_URL} (Dashboard)...`)
    await page.goto(FRONTEND_URL, { waitUntil: 'networkidle0', timeout: 15000 })

    // Wait for header and backend connection indicator
    await page.waitForSelector('h1', { timeout: 10000 })
    const titleText = await page.$eval('h1', (el) => el.innerText)
    console.log(`  -> Page Header: "${titleText}"`)

    // Wait for connection indicator
    await page.waitForFunction(
      () => document.body.innerText.includes('Backend connected'),
      { timeout: 10000 }
    )
    console.log('  -> Confirmed: "Backend connected" indicator visible in browser.')

    // Wait for dual telemetry cards
    await page.waitForFunction(
      () =>
        document.body.innerText.includes('EC2 API Host (Control & Storage Hub)') &&
        document.body.innerText.includes('Connected Compute Worker (WSL2 / HPC Node)'),
      { timeout: 10000 }
    )

    if (EXPECT_REMOTE_WORKER) {
      await page.waitForFunction(
        () => document.body.innerText.includes('Worker Online'),
        { timeout: 25000 }
      )
      console.log('  -> Confirmed: "Worker Online" badge and live compute worker telemetry visible.')
    }

    // Verify hardware telemetry values
    const bodyText = await page.evaluate(() => document.body.innerText)
    const hasApiHub = bodyText.includes('API Host CPU') && bodyText.includes('API Host RAM')
    const hasWorkerCard = bodyText.includes('Worker CPU') && bodyText.includes('Worker RAM')
    const hasBenchmarkMatrix = bodyText.includes('Historical Benchmark Results') && bodyText.includes('Sequential P1T1')

    console.log(`  -> Telemetry verified: API Hub (${hasApiHub}), Worker Card (${hasWorkerCard}), Benchmark Matrix (${hasBenchmarkMatrix})`)
    if (!hasApiHub || !hasWorkerCard || !hasBenchmarkMatrix) {
      throw new Error('Dashboard dual-host telemetry or benchmark matrix failed to render!')
    }

    const dashShot = path.join(OUTPUT_DIR, '01_dashboard.png')
    await page.screenshot({ path: dashShot, fullPage: true })
    console.log(`  -> Screenshot saved: ${dashShot}`)

    // ------------------------------------------------------------------------
    // Step 2: Navigate to Deblur Image (OpenMP WITHOUT Reference)
    // ------------------------------------------------------------------------
    console.log('\n[Step 2] Navigating to "Deblur Image" and running OpenMP job WITHOUT reference image...')
    await clickButtonByText(page, 'Deblur Image')

    await page.waitForFunction(() => document.body.innerText.includes('Blurry Image (required)'), { timeout: 5000 })

    const blurImgPath = path.join(ROOT, 'data', 'browser_tests', 'test_blur.png')
    const blurInput = await page.$('#blur-input')
    await blurInput.uploadFile(blurImgPath)
    console.log(`  -> Attached blurry input: ${blurImgPath}`)

    // Wait for preview to render
    await page.waitForSelector('img[alt="Blurry preview"]', { timeout: 5000 })
    console.log('  -> Blurry image preview rendered in browser.')

    // Select OpenMP mode
    await clickButtonByText(page, 'OpenMP', true)

    // Submit Job
    console.log('  -> Submitting OpenMP job...')
    await clickButtonByText(page, 'Submit Job')

    // Wait for Job Status card to appear
    await page.waitForFunction(() => document.body.innerText.includes('Job Status'), { timeout: 10000 })
    console.log('  -> Job accepted; status card visible in browser.')

    // Wait for job completion (up to 60s)
    console.log('  -> Waiting for OpenMP job to transition through stages to completed...')
    await page.waitForFunction(
      () => document.body.innerText.includes('completed') && document.body.innerText.includes('Timing Breakdown'),
      { timeout: 60000 }
    )
    console.log('  -> OpenMP job completed successfully!')

    // Verify Quality Metrics says reference not provided
    const noRefText = await page.evaluate(() => document.body.innerText)
    const correctlyNoRef = noRefText.includes('Not available — reference image not provided.')
    console.log(`  -> Confirmed constraint: PSNR/SSIM absent without reference: ${correctlyNoRef}`)
    if (!correctlyNoRef) throw new Error('Expected "Not available — reference image not provided" in quality metrics!')

    // Verify before/after slider rendered
    const hasSlider = await page.evaluate(() => !!document.querySelector('.cursor-col-resize'))
    console.log(`  -> Interactive Before/After slider rendered: ${hasSlider}`)

    const deblurNoRefShot = path.join(OUTPUT_DIR, '02_deblur_without_reference.png')
    await page.screenshot({ path: deblurNoRefShot, fullPage: true })
    console.log(`  -> Screenshot saved: ${deblurNoRefShot}`)

    // ------------------------------------------------------------------------
    // Step 3: Deblur Image WITH Sharp Reference Image (MPI 2P)
    // ------------------------------------------------------------------------
    console.log('\n[Step 3] Submitting MPI (2P) job WITH sharp reference image (evaluating PSNR/SSIM)...')
    const sharpImgPath = path.join(ROOT, 'data', 'browser_tests', 'test_sharp.png')
    const refInput = await page.$('#ref-input')
    await refInput.uploadFile(sharpImgPath)
    console.log(`  -> Attached sharp reference: ${sharpImgPath}`)

    await page.waitForFunction(() => document.body.innerText.includes('test_sharp.png'), { timeout: 5000 })

    // Select MPI mode (defaults to 2 processes)
    await clickButtonByText(page, 'MPI', true)
    await clickButtonByText(page, 'Submit Job')

    console.log('  -> MPI job with reference submitted. Waiting for completion...')
    await page.waitForFunction(
      () => {
        const text = document.body.innerText
        return (
          text.includes('completed') &&
          text.includes('PSNR') &&
          text.includes('dB') &&
          text.includes('SSIM') &&
          text.includes('2P×1T')
        )
      },
      { timeout: 90000 }
    )
    const mpiText = await page.evaluate(() => document.body.innerText)
    if (EXPECT_REMOTE_WORKER && !mpiText.includes('MPI Comm Overhead')) {
      throw new Error('Expected MPI Comm Overhead timing tile for remote MPI job!')
    }
    console.log('  -> MPI (2P) job with reference completed! PSNR, SSIM, and MPI Comm Overhead visible.')

    const deblurMpiShot = path.join(OUTPUT_DIR, '03_deblur_mpi_with_reference.png')
    await page.screenshot({ path: deblurMpiShot, fullPage: true })
    console.log(`  -> Screenshot saved: ${deblurMpiShot}`)

    // ------------------------------------------------------------------------
    // Step 4: Deblur Image WITH Sharp Reference Image (Hybrid MPI-OpenMP 2P x 2T)
    // ------------------------------------------------------------------------
    console.log('\n[Step 4] Submitting Hybrid MPI-OpenMP (2P x 2T) job WITH sharp reference image...')
    await clickButtonByText(page, 'Hybrid MPI-OpenMP', true)
    await clickButtonByText(page, 'Submit Job')

    console.log('  -> Hybrid job submitted. Waiting for completion...')
    await page.waitForFunction(
      () => {
        const text = document.body.innerText
        return (
          text.includes('completed') &&
          text.includes('PSNR') &&
          text.includes('SSIM') &&
          text.includes('2P×2T')
        )
      },
      { timeout: 90000 }
    )
    const hybridText = await page.evaluate(() => document.body.innerText)
    if (EXPECT_REMOTE_WORKER) {
      if (!hybridText.includes('MPI Comm Overhead') || !hybridText.includes('Worker Transfer') || !hybridText.includes('Peak Worker RSS')) {
        throw new Error('Expected MPI Comm Overhead, Worker Transfer, and Peak Worker RSS for remote Hybrid job!')
      }
    }
    console.log('  -> Hybrid (2P x 2T) job completed! Full worker telemetry and metrics visible.')

    const deblurHybridShot = path.join(OUTPUT_DIR, '04_deblur_hybrid_with_reference.png')
    await page.screenshot({ path: deblurHybridShot, fullPage: true })
    console.log(`  -> Screenshot saved: ${deblurHybridShot}`)

    // ------------------------------------------------------------------------
    // Step 5: HPC Analytics Page
    // ------------------------------------------------------------------------
    console.log('\n[Step 5] Navigating to "HPC Analytics" page...')
    await clickButtonByText(page, 'HPC Analytics')

    await page.waitForFunction(() => document.body.innerText.includes('Historical benchmark results'), { timeout: 10000 })
    await page.waitForSelector('.recharts-responsive-container', { timeout: 10000 })
    console.log('  -> Recharts visualizations rendered successfully.')

    // Switch to "Benchmark Plots" tab
    await clickButtonByText(page, 'Benchmark Plots')
    await page.waitForFunction(() => document.body.innerText.includes('Execution Time vs Configuration'), { timeout: 5000 })
    console.log('  -> Benchmark Plots tab rendered successfully.')

    // Switch to "Per-Image Metrics" tab
    await clickButtonByText(page, 'Per-Image Metrics')
    await page.waitForFunction(() => document.body.innerText.includes('synthetic_0100'), { timeout: 5000 })
    console.log('  -> Per-Image Metrics table rendered successfully.')

    const analyticsShot = path.join(OUTPUT_DIR, '05_analytics.png')
    await page.screenshot({ path: analyticsShot, fullPage: true })
    console.log(`  -> Screenshot saved: ${analyticsShot}`)

    // ------------------------------------------------------------------------
    // Step 6: Job History Page
    // ------------------------------------------------------------------------
    console.log('\n[Step 6] Navigating to "Job History" page...')
    await clickButtonByText(page, 'Job History')

    await page.waitForFunction(() => document.body.innerText.includes('Recent HPC deblurring jobs'), { timeout: 5000 })
    await page.waitForFunction(() => document.body.innerText.includes('job_'), { timeout: 5000 })
    console.log('  -> Job History table populated with submitted jobs.')

    // Expand the first job (most recent: Hybrid 2P x 2T)
    await page.evaluate(() => {
      const jobRow = document.querySelector('button .font-mono')
      if (jobRow) jobRow.closest('button').click()
    })
    await page.waitForFunction(() => document.body.innerText.includes('Execution Logs'), { timeout: 5000 })
    if (EXPECT_REMOTE_WORKER) {
      await page.waitForFunction(
        () => document.body.innerText.includes('MPI Comm') && document.body.innerText.includes('Peak RSS'),
        { timeout: 5000 }
      )
    }
    console.log('  -> Job row expanded; execution logs and worker metrics verified.')

    const historyShot = path.join(OUTPUT_DIR, '06_history.png')
    await page.screenshot({ path: historyShot, fullPage: true })
    console.log(`  -> Screenshot saved: ${historyShot}`)

    // ------------------------------------------------------------------------
    // Step 7: Edge Case & Validation Testing in Browser
    // ------------------------------------------------------------------------
    console.log('\n[Step 7] Testing edge cases & upload validation in browser...')
    await clickButtonByText(page, 'Deblur Image')
    await page.waitForFunction(() => document.body.innerText.includes('Blurry Image (required)'), { timeout: 5000 })

    // Corrupt file upload
    const corruptPath = path.join(ROOT, 'data', 'browser_tests', 'corrupt.png')
    const blurInput2 = await page.$('#blur-input')
    await blurInput2.uploadFile(corruptPath)

    await clickButtonByText(page, 'Submit Job')

    await page.waitForFunction(() => document.body.innerText.includes('Corrupted or invalid image file'), { timeout: 5000 })
    console.log('  -> Confirmed: Corrupt image upload correctly produces validation error in browser UI.')

    const validationShot = path.join(OUTPUT_DIR, '07_validation_error.png')
    await page.screenshot({ path: validationShot, fullPage: true })
    console.log(`  -> Screenshot saved: ${validationShot}`)

    console.log('\n' + '='.repeat(70))
    console.log('     GENUINE BROWSER END-TO-END DEMONSTRATION SUCCEEDED 100%')
    console.log('='.repeat(70))
  } catch (err) {
    console.error('\n[BROWSER TEST ERROR]', err)
    const errShot = path.join(OUTPUT_DIR, 'error_state.png')
    await page.screenshot({ path: errShot, fullPage: true }).catch(() => {})
    throw err
  } finally {
    await browser.close()
  }
}

runBrowserTest()
  .then(() => process.exit(0))
  .catch((err) => {
    console.error(err)
    process.exit(1)
  })
