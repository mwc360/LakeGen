import posixpath
import re
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import List, Optional
from urllib.parse import urlparse

import fsspec
from fsspec import AbstractFileSystem

from lakegen.utils.utils import to_unix_path


class _TPCrsGen:
    """
    Base class for TPC data generation via the Rust-based `tpcgen-cli` (https://github.com/datafusion-contrib/tpcgen-rs).
    PLEASE DO NOT INSTANTIATE THIS CLASS DIRECTLY. Use the TPCHGen and TPCDSGen subclasses instead.
    """
    GEN_TYPE = ''  # benchmark subcommand passed to tpcgen-cli: 'tpch' or 'tpcds'
    GEN_TABLE_REGISTRY: List[str] = []
    # Approximate size (GB, ZSTD(1) parquet) of each table at SF1000, used to pick the number of output files
    SF1000_SIZE_GB_DICT: dict = {}
    # Standalone legacy CLI that can be used if `tpcgen-cli` isn't installed (TPC-H only: `tpchgen-cli`)
    LEGACY_CLI: Optional[str] = None
    TARGET_FILE_SIZE_MAP = [
        (10, 128), # up to 10GB -> 128MB files
        (1024, 256), # up to 1TB -> 256MB files
        (5120, 512), # up to 5TB -> 512MB files
        (10240, 1024) # up to 10TB and larger -> 1GB files
    ]
    SUPPORTED_COMPRESSION = ["UNCOMPRESSED", "SNAPPY", "GZIP", "BROTLI", "LZ4", "LZ4_RAW", "ZSTD"]

    # Class-level lock for thread-safe printing
    _print_lock = threading.Lock()

    def __init__(self, scale_factor: int, target_folder_uri: str, target_row_group_size_mb: int = 128, compression: str = "ZSTD(1)", table_list: Optional[list] = None, multithreading: bool = True) -> None:
        """
        Initialize the TPC data generator with a scale factor.

        Parameters
        ----------
        scale_factor: int
            The scale factor for the data generation.
        target_folder_uri: str
            Test data will be written to this location where tables are represented as folders containing parquet files.
        target_row_group_size_mb: int, default=128
            Desired row group size for the generated parquet files.
        compression: str, default="ZSTD(1)"
            Compression codec to use for the generated parquet files.
            Supports codecs: "UNCOMPRESSED", "SNAPPY", "GZIP(compression_level)", "BROTLI(compression_level)", "LZ4", "LZ4_RAW", "ZSTD(compression_level)"
        table_list: list, optional
            Subset of tables to generate. Defaults to all tables.
        multithreading: bool, default=True
            Generate tables in parallel.
        """
        self.scale_factor = scale_factor
        uri_scheme = urlparse(target_folder_uri).scheme

        # Allow local file systems: no scheme, file://, or Windows drive letters
        cloud_schemes = {'s3', 'gs', 'gcs', 'abfs', 'abfss', 'adl', 'wasb', 'wasbs'}

        if uri_scheme in cloud_schemes:
            raise ValueError(f"{uri_scheme} protocol is not currently supported for TPC data generation. Please use a local file system path or mount the storage location.")

        if compression.split('(')[0] not in self.SUPPORTED_COMPRESSION:
            raise ValueError(f"Unsupported compression codec: {compression}")

        self.fs: AbstractFileSystem = fsspec.filesystem("file")
        self.target_folder_uri = to_unix_path(target_folder_uri)
        self.target_row_group_size_mb = int(target_row_group_size_mb * 2.6) # 2.6 for uncompressed-> ZSTD(1) compression ratio
        self.compression = compression
        self.table_list = table_list
        self.multithreading = multithreading
        self._cli_prefix = self._resolve_cli()

    @staticmethod
    def _find_executable(name: str) -> Optional[str]:
        # Try PATH first, then the active interpreter's scripts dir (e.g. a venv that isn't on PATH)
        path = shutil.which(name) or shutil.which(name, path=str(Path(sys.executable).parent))
        if path:
            return path

        # Fallback to Windows user Scripts directory
        user_scripts = Path.home() / "AppData" / "Roaming" / "Python" / f"Python{sys.version_info.major}{sys.version_info.minor}" / "Scripts" / f"{name}.exe"
        if user_scripts.exists():
            return str(user_scripts)
        return None

    def _resolve_cli(self) -> List[str]:
        """Return the command prefix that writes parquet for this benchmark."""
        exe = self._find_executable("tpcgen-cli")
        if exe:
            return [exe, self.GEN_TYPE, "parquet"]

        legacy_exe = self._find_executable(self.LEGACY_CLI) if self.LEGACY_CLI else None
        if legacy_exe:
            try:
                out = subprocess.run([legacy_exe, "--version"], capture_output=True, text=True, check=True).stdout
                major = int(re.search(r"(\d+)\.\d+", out).group(1))
            except (OSError, subprocess.CalledProcessError, AttributeError, ValueError):
                major = 3
            # tpchgen-cli >= 3.0 uses the `parquet` subcommand, older versions use `--format parquet`
            return [legacy_exe, "parquet"] if major >= 3 else [legacy_exe]

        raise ImportError(
            f"tpcgen-cli is used for data generation but is not installed. "
            f"Install using `%pip install lakegen[{self.GEN_TYPE}]` (or `%pip install tpcgen-cli`)"
        )

    def run(self) -> None:
        """
        This method uses multithreading to generate individual tables in parallel using
        a rust-based TPC data generation utility. Each table is generated with an optimal
        number of parts (based on the GEN_SF1000_FILE_COUNT_MAP) to target having files around 1GB.
        """
        
        # cleanup target directory
        def clean_dir(path: str) -> None:
            if self.fs.exists(path):
                self.fs.rm(path, recursive=True)
            self.fs.mkdirs(path, exist_ok=True)

        if self.table_list is None:
            clean_dir(self.target_folder_uri)
        else:
            for table_name in self.table_list:
                table_path = posixpath.join(self.target_folder_uri, table_name)
                clean_dir(table_path)
        
        if self.table_list is None:
            tables = self.GEN_TABLE_REGISTRY
        else:
            tables = [table for table in self.GEN_TABLE_REGISTRY if table in self.table_list]
        
        print(f"🚀 Starting parallel generation of {len(tables)} tables with multithreading...")
        print(f"📊 Scale Factor: {self.scale_factor}")
        print(f"📁 Output Directory: {self.target_folder_uri}")
        
        completed_tables = []
        failed_tables = []
        
        if self.multithreading:
            with ThreadPoolExecutor() as executor:
                future_to_table = {
                    executor.submit(self._generate_table, table_name): table_name 
                    for table_name in tables
                }

                for future in as_completed(future_to_table):
                    table_name = future_to_table[future]
                    try:
                        result = future.result()
                        if result:
                            completed_tables.append(table_name)
                            print(f"✅ {table_name} - Generation completed successfully")
                        else:
                            failed_tables.append(table_name)
                            print(f"❌ {table_name} - Generation failed")
                    except Exception as exc:
                        failed_tables.append(table_name)
                        print(f"❌ {table_name} - Generation failed with exception: {exc}")
        else:
            for table_name in tables:
                result = self._generate_table(table_name)
                if result:
                    completed_tables.append(table_name)
                    print(f"✅ {table_name} - Generation completed successfully")
                else:
                    failed_tables.append(table_name)
                    print(f"❌ {table_name} - Generation failed")
        
        print(f"\n📋 Generation Summary:")
        print(f"   ✅ Successfully generated: {len(completed_tables)} tables")
        if completed_tables:
            print(f"      Tables: {', '.join(completed_tables)}")
        
        if failed_tables:
            print(f"   ❌ Failed to generate: {len(failed_tables)} tables")
            print(f"      Tables: {', '.join(failed_tables)}")
            raise RuntimeError(f"Failed to generate {len(failed_tables)} tables: {', '.join(failed_tables)}")
        else:
            print(f"🎉 All {len(tables)} tables generated successfully!")
    
    def _generate_table(self, table_name: str) -> bool:
        """
        Generate a single table using the optimal number of parts.
        
        Parameters
        ----------
        table_name: str
            Name of the table to generate
            
        Returns
        -------
        bool
            True if generation was successful, False otherwise
        """
        def find_target_size(size: float) -> int:
            for threshold_gb, target_mb in self.TARGET_FILE_SIZE_MAP:
                if size < threshold_gb:
                    return target_mb
            return 1024

        # Scale the parts based on the scale factor and size of the table
        sf1000_size_gb = self.SF1000_SIZE_GB_DICT.get(table_name, 0)
        scale_adj_size_gb = sf1000_size_gb * (self.scale_factor / 1000.0)
        target_size_mb = find_target_size(scale_adj_size_gb)
        optimal_parts = max(round(scale_adj_size_gb * 1024 / target_size_mb), 1)
                
        print(f"🔧 {table_name} - Using {optimal_parts} parts (target file size: {target_size_mb}mb)")
        
        # ensure that 128mb target files have a single row group
        adj_row_group_target_mb = 1024 if target_size_mb == 128 else self.target_row_group_size_mb
        # Build command for individual table generation
        row_group_bytes = str(adj_row_group_target_mb * 1024 * 1024)
        cmd = [
            *self._cli_prefix,
            "--scale-factor", str(self.scale_factor),
            "--output-dir", self.target_folder_uri,
            "--parts", str(optimal_parts),
            "--tables", table_name,
        ]
        if self._cli_prefix[-1] == "parquet":
            cmd += ["--row-group-bytes", row_group_bytes, "--compression", self.compression]
        else:  # legacy tpchgen-cli < 3.0
            cmd += ["--format", "parquet", "--parquet-row-group-bytes", row_group_bytes, "--parquet-compression", self.compression]

        try:
            result = subprocess.run(cmd, capture_output=True, text=True, check=True)
            if result.stdout:
                with self._print_lock:
                    print(f"📝 {table_name} output:")
                    for line in result.stdout.strip().split('\n'):
                        if line.strip():
                            print(f"   {line}")
            return True
            
        except subprocess.CalledProcessError as e:
            with self._print_lock:
                print(f"❌ {table_name} failed:")
                if e.stdout:
                    print(f"   stdout: {e.stdout}")
                if e.stderr:
                    print(f"   stderr: {e.stderr}")
            return False
        except Exception as e:
            with self._print_lock:
                print(f"❌ {table_name} failed with exception: {e}")
            return False