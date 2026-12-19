import { fileRelativePath, type SelectedFile } from "./tasks.ts";

export function selectedFiles(files: FileList | null): SelectedFile[] {
  return Array.from(files ?? [], file => ({ file, relativePath: fileRelativePath(file) }));
}

function readFileEntry(entry: FileSystemFileEntry) {
  return new Promise<File>((resolve, reject) => entry.file(resolve, reject));
}

function readDirectoryEntries(entry: FileSystemDirectoryEntry): Promise<FileSystemEntry[]> {
  const reader = entry.createReader();
  const entries: FileSystemEntry[] = [];
  return new Promise((resolve, reject) => {
    const readNext = () => {
      reader.readEntries(batch => {
        if (!batch.length) {
          resolve(entries);
          return;
        }
        entries.push(...batch);
        readNext();
      }, reject);
    };
    readNext();
  });
}

async function collectEntry(entry: FileSystemEntry, relativePath = entry.name): Promise<SelectedFile[]> {
  if (entry.isFile) return [{ file: await readFileEntry(entry as FileSystemFileEntry), relativePath }];
  const children = await readDirectoryEntries(entry as FileSystemDirectoryEntry);
  const files: SelectedFile[] = [];
  for (const child of children) {
    files.push(...await collectEntry(child, relativePath + "/" + child.name));
  }
  return files;
}

export async function droppedFiles(transfer: DataTransfer): Promise<SelectedFile[]> {
  const entries = Array.from(transfer.items ?? [])
    .filter(item => item.kind === "file")
    .map(item => item.webkitGetAsEntry?.())
    .filter((entry): entry is FileSystemEntry => Boolean(entry));
  if (!entries.length) return selectedFiles(transfer.files);
  return (await Promise.all(entries.map(entry => collectEntry(entry)))).flat();
}
