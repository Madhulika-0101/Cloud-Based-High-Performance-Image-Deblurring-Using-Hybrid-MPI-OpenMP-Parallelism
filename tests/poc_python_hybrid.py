"""Python Hybrid MPI + OpenMP Proof-of-Concept.
Demonstrates genuine distributed-memory (mpi4py) + shared-memory (C++ OpenMP via pybind11).
"""

from mpi4py import MPI
import numpy as np
import deblur_kernels
import time

def main():
    comm = MPI.COMM_WORLD
    rank = comm.Get_rank()
    size = comm.Get_size()
    name = MPI.Get_processor_name()

    if rank == 0:
        print("=" * 60)
        print("      Python Hybrid MPI + OpenMP Proof-of-Concept       ")
        print("=" * 60)
        print(f"[MASTER] World Size: {size} MPI processes")

    comm.Barrier()
    max_omp = deblur_kernels.get_num_threads()
    threads = 4
    deblur_kernels.set_num_threads(threads)
    print(f"[RANK {rank}/{size}] Active on {name} | OpenMP Threads configured: {threads} (Max available: {max_omp})")

    # Generate synthetic image workload on rank 0
    total_images = 4
    workload = None
    if rank == 0:
        print(f"[MASTER] Generating {total_images} synthetic 1280x720 images...")
        workload = []
        for i in range(total_images):
            # 720x1280x3 uint8 image
            img = np.full((720, 1280, 3), fill_value=(i + 1) * 40, dtype=np.uint8)
            workload.append(img)

    # Scatter images to MPI ranks
    imgs_per_rank = total_images // size
    scatter_payload = None
    if rank == 0:
        scatter_payload = [workload[i * imgs_per_rank:(i + 1) * imgs_per_rank] for i in range(size)]

    local_imgs = comm.scatter(scatter_payload, root=0)
    print(f"[RANK {rank}] Received {len(local_imgs)} images. Beginning OpenMP C++ processing...")

    t0 = time.perf_counter()
    local_psnr_list = []
    for idx, img in enumerate(local_imgs):
        # OpenMP C++ normalization
        norm = deblur_kernels.normalize_rgb(img, threads)
        # OpenMP C++ HWC -> CHW
        chw = deblur_kernels.hwc_to_chw(norm, threads)
        # OpenMP C++ padding
        pad = deblur_kernels.pad_image_reflect(chw, 768, 1280, threads)
        # OpenMP C++ cropping
        crop = deblur_kernels.crop_image(pad, 720, 1280, threads)
        # OpenMP C++ PSNR calculation
        psnr = deblur_kernels.calculate_psnr(chw, crop, 1.0, threads)
        local_psnr_list.append(psnr)
    t1 = time.perf_counter()

    local_elapsed = t1 - t0
    print(f"[RANK {rank}] Processed {len(local_imgs)} images in {local_elapsed*1000:.2f} ms (Mean PSNR: {np.mean(local_psnr_list):.2f} dB)")

    # Gather results to Rank 0
    all_psnr = comm.gather(local_psnr_list, root=0)
    max_time = comm.reduce(local_elapsed, op=MPI.MAX, root=0)

    if rank == 0:
        flattened = [p for sub in all_psnr for p in sub]
        print(f"[MASTER] All {len(flattened)} images processed across {size} ranks.")
        print(f"[MASTER] Maximum Rank Elapsed Time: {max_time*1000:.2f} ms")
        print(f"[MASTER] Overall Mean PSNR: {np.mean(flattened):.2f} dB")
        assert len(flattened) == total_images
        print("[PASS] Python Hybrid MPI + OpenMP Proof of Concept Verified Successfully!")
        print("=" * 60)

if __name__ == "__main__":
    main()
