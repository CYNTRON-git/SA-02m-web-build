"""Official iHost ARMv7 image, pinned regular files only. No third-party binaries in Git."""
REPOSITORY = "ihost-open-source-project/hassio-ihost-silabs-multiprotocol-armv7"
MANIFEST = "372e373efebe29507efd42a3cf15141e04a2442141398f75bfd81ef0f11d7591"
LAYERS = (
    ("8bfe84888d492a503ab56453485ad59939c94b3f01a806eec92c6adffb000206", 818092, (
        ("usr/local/bin/zigbeed", "zigbeed",
         "eca38439ff9950144ef7bbadf96a5611d544b0ea6b85a9f62b6e8d2e0f855106"),
    )),
    ("e15f11c3a41046f225550c0573ed1c0c826b35ec6d23dc1be9e21ea9736b628a", 161137, (
        ("usr/local/bin/cpcd", "cpcd",
         "33864e4ea9c0fc905a83dd3c1b43087c3922e5bfba08abc66366139af32bd1b2"),
        ("usr/local/lib/libcpc.so.4.6.1.0", "libcpc.so.3",
         "ca836475a39473775d9637c9db61036098e42f7d90d6e77bbaf39c6c7fa41162"),
    )),
    ("f6cf26d8670a853bf64a4d1a8e5b4d1f93d3c4bc02a0da21a7967650eeb85e84", 7981, (
        ("usr/local/etc/zigbeed.conf", "zigbeed.conf",
         "af6a1c34d35cea16fabd9b5f792c91aed83e2ddab00aa06b6dd2f47ece1919ae"),
        ("usr/local/share/cpcd.conf", "cpcd.conf.in",
         "9008e91f745a1afd8a8c1bb487466a64c664227509541fdf0779b9d998a5a71d"),
    )),
    ("06a0978056f85e0978d867046256c9f6d1de0215b5ef2c3ee313e94fab4f748b", 101385129, (
        ("usr/sbin/otbr-agent", "otbr-agent",
         "5fc9038e055c3d73c695caa2c55348e46bb6bb7e7cd0250ce184ef137e75e8bd"),
        ("usr/sbin/mdnsd", "mdnsd",
         "b9624d1903312852e37d7076e35c8b02271a1360485401eca341cc9d57ea67a4"),
        ("usr/lib/libdns_sd.so.1", "libdns_sd.so",
         "2fb8cff981299c5d8d86be46235ae70965f3eba0c8b1354d19aeb52b461815c0"),
        ("usr/lib/arm-linux-gnueabihf/libmnl.so.0.2.0", "libmnl.so.0",
         "51b37fb6812ca4e28540bc2db6e3539192f6c85441817095cd4796ac9842e9a2"),
        ("usr/lib/arm-linux-gnueabihf/libnetfilter_queue.so.1.5.0", "libnetfilter_queue.so.1",
         "89cdfc9008afb8ef5f8019b35f4f0e5ad9194a62c31ea07e5c8bf0239f884b10"),
        ("usr/lib/arm-linux-gnueabihf/libnfnetlink.so.0.2.0", "libnfnetlink.so.0",
         "e941c2fc073f7680d369566de787853bd0a87cb2fa26e3aaf3f361a3884563f8"),
        ("usr/lib/arm-linux-gnueabihf/libprotobuf-lite.so.23.0.4", "libprotobuf-lite.so.23",
         "41bbb82b6a7b85c44dc8c49b563cef13d814b0847afa53ca5e426ec0f3f6b2cf"),
    )),
)
