import { DIRECTORY_ICON_SIZE, directory_icon_schema } from '@tldrack/schemas/launch-directories.ts';

/** Keep the whole image, including transparency. Only the re-encoded square leaves the browser. */
export async function directory_thumbnail(file: File): Promise<string> {
    if (!['image/png', 'image/jpeg', 'image/webp', 'image/gif'].includes(file.type) || file.size > 10 * 1024 * 1024)
        throw new Error('Choose a PNG, JPEG, WebP or GIF up to 10 MB.');
    const image = await createImageBitmap(file).catch(() => null);
    if (!image) throw new Error('Could not read this image. Try another file.');
    try {
        const size = DIRECTORY_ICON_SIZE;
        const canvas = document.createElement('canvas');
        canvas.width = canvas.height = size;
        const ctx = canvas.getContext('2d');
        if (!ctx) throw new Error('Could not create the thumbnail.');
        const scale = size / Math.max(image.width, image.height);
        const width = image.width * scale;
        const height = image.height * scale;
        ctx.imageSmoothingQuality = 'high';
        ctx.drawImage(image, (size - width) / 2, (size - height) / 2, width, height);
        const result = directory_icon_schema.safeParse(canvas.toDataURL());
        if (!result.success) throw new Error('Could not create the thumbnail. Try a smaller image.');
        return result.data;
    } finally {
        image.close();
    }
}
