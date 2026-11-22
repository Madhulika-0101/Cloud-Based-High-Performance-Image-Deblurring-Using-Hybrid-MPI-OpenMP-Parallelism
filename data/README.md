# GoPro Deblurring Dataset

The dataset directory stores the official GoPro Motion Deblurring Dataset.

## Expected Directory Structure

```
data/
└── GoPro/
    ├── train/
    │   ├── blur/
    │   └── sharp/
    └── test/
        ├── blur/
        └── sharp/
```

- **Pairs:** 3,214 image pairs total (2,103 train, 1,111 test) at 1280x720 resolution.
- **Reference:** Seungjun Nah, Tae Hyun Kim, Kyoung Mu Lee, "Deep Multi-scale Convolutional Neural Network for Dynamic Scene Deblurring", CVPR 2017.
